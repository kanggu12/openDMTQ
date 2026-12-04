"""Tests for the locks, quests and mails behind the admin pages (admin/goals.py, locks.py, quests.py, mails.py): for how many players a lock
is open, worked out for all of them at once as the judge has it for each, what is settled for one player by hand, the ready-made lines
beside an owner's own quests, who a mail is for, and what the log of changes says. Their routes are in test_api.py; what the game server
makes of the same tables, in tests/game/goals.php.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there)."""

import base64
import hashlib
import io
import json
import random
import sqlite3
import threading
import time
import unittest
from unittest import mock

from tests import admin_db
from tests.test_admin import HAVE_FLASK, Install, member_rows

if HAVE_FLASK:
    from opendmtq_tools import admin, conditions
    from opendmtq_tools.admin import game, goals, locks, mails, quests
    from opendmtq_tools.admin.core import Refused

# Thirty songs of three charts each, one of them hidden; what a player equips.
SONGS = [{"song_id": s, "name": f"made{s}", "full_name": f"Made {s}", "artist_name": "Ann", "genre": "Pop", **({"hidden_yn": "Y"} if s == 30 else {}),
          "song_patterns": [{"pattern_id": s * 10 + n, "line": 3 + n, "signature": (s + n) % 4, "difficulty": 1 + (s + n) % 10} for n in range(3)]} for s in range(1, 31)]
CATALOG = {"items": [30001], "point_charts": [{"pattern_id": 11, "point_type": 1, "point_value": 300}], "unlock_product": None, "products": {},
           "gear": {"C": [[30001, "Made Partner"]], "N": [[90001, "Made Note"]]}, "names": {"en": {"90001": "Note"}, "ko": {"90001": "노트"}},
           "achievements": {"en": {"1": "Ten"}, "ko": {"1": "열"}}}


def noted():
    """The changes this request has noted so far: (what, target, which player)."""
    return [(what, target, extra.get("player")) for what, target, _, extra in getattr(admin.core.g, "changes", [])]


class Server(Install):
    """A server with five players, their plays, and the songs; every call as an admin's request."""

    def __enter__(self):
        super().__enter__()
        self._content = mock.patch.object(admin.songs, "CONTENT", self.path("none"))
        self._content.start()
        self.write("custom/songList.json", json.dumps(SONGS))
        self.write("custom/catalog.json", json.dumps(CATALOG))
        member_rows(self.db, [(n, f"P{n}", f"phone-{n}") for n in range(1, 6)])
        self.context = admin.app.test_request_context()
        self.context.push()
        return self

    def __exit__(self, *exc):
        self.context.pop()
        self._content.stop()
        return super().__exit__(*exc)

    def put(self, sql, rows):
        with sqlite3.connect(self.db) as con:
            con.executemany(sql, rows)

    def play(self, guid, chart, grade="A", score=900000, judgement=900, combo="N", perfect="N", plays=1):
        self.put("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, plays, clears) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 [(chart, guid, score, grade, combo, perfect, judgement, plays, plays if grade != "F" else 0)])
        self.put("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (?, ?, ?, ?, ?, 1, 1)", [(guid, chart, score, grade, judgement)] * plays)

    def level(self, guid, level, mpoint=0):
        self.put("INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (?, ?, 0, ?, 0, 1)", [(guid, mpoint, game.level_exp(level))])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LocksTest(unittest.TestCase):
    def refused(self, code, work, *args):
        with self.assertRaises(Refused) as e:
            work(*args)
        self.assertEqual(e.exception.code, code)
        return e.exception

    def test_for_how_many_a_lock_is_open_is_what_the_judge_says_of_each(self):
        # Two hundred locks of every kind of rule, on songs, charts and items, against the judge for each player alone.
        dice = random.Random(41)
        with Server() as inst:
            for guid in (1, 2, 3):
                inst.level(guid, 10 * guid, 5000 * guid)
                for chart in dice.sample([p["pattern_id"] for s in SONGS for p in s["song_patterns"]], 25):
                    inst.play(guid, chart, dice.choice("SABCF"), dice.randint(100000, 1200000), dice.randint(500, 1000), dice.choice("YN"), "N", dice.randint(1, 4))
            # Some bests that do not count, or another one does.
            inst.put("UPDATE Play SET counted = ?, plays = plays - 1 WHERE pattern_id % 7 = ?", [("[]", 0), ('["C",500000,710,false,false]', 1)])
            inst.put("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (?, 1, 0, '[1]', 1, 1)", [(2,), (4,)])
            # By hand, over nothing and over a payment, and what was paid, given and told.
            inst.put("INSERT INTO PlayerOpen (guid, kind, target, state, how, hand, at) VALUES (?, ?, ?, ?, ?, ?, 1)",
                     [(1, "song", 5, "open", "paid", "closed"), (2, "song", 5, "", "", "open"), (3, "chart", 51, "open", "mail", ""), (4, "song", 7, "", "", "closed"), (5, "song", 6, "told", "rule", "")])
            inst.put("INSERT INTO PlayerItem (guid, item_id, owned, how, at) VALUES (?, 90001, ?, 'given', 1)", [(1, 1), (2, 0)])
            rules = [lambda: {"type": "level", "value": dice.choice([1, 10, 15, 25, 99])}, lambda: {"type": "max", "value": 5000}, lambda: {"type": "quest", "value": 1},
                     lambda: {"type": "record", "what": dice.choice(["clear", "all_combo"]), "count": dice.randint(1, 12)},
                     lambda: {"type": "record", "what": "grade", "value": "A", "line": dice.choice([3, 4, 5]), "count": dice.randint(1, 5)},
                     lambda: {"type": "achievement", "value": dice.choice([1, 2, 11, 12, 13])}, lambda: {"type": "plays", "value": dice.randint(10, 60)},
                     lambda: {"type": "date", "value": int(time.time()) + dice.choice([-100, 9000])}, lambda: {"type": "given"}, lambda: {"type": "nobody"}]
            wanted = []
            for n in range(200):
                kind = ("song", "chart", "item")[n % 3]
                target = {"song": n % 30 + 1, "chart": (n % 30 + 1) * 10 + n % 2, "item": 90001}[kind]
                some = [dice.choice(rules)() for _ in range(dice.randint(1, 3))]
                wanted.append(({"mode": dice.choice(["any", "all"]), "rules": [r for r in some if kind == "song" or r["type"] != "max"] or [{"type": "nobody"}],
                                "keep_played": n % 2, "from_at": dice.choice([None, None, int(time.time()) + 500]), "until_at": None}, kind, target))

            def agree(locks=wanted):
                """As the judge has it for each player alone, whatever was kept from before: the counts, and how often bests were read for them."""
                with admin.core.db() as con:
                    known = goals.Known(con)
                    with mock.patch.object(goals.Everyone, "_bests", autospec=True, side_effect=goals.Everyone._bests) as read:
                        counted = goals.Everyone(con, known).open_for(locks)
                    alone = [goals.Everyone(con, known, only=guid).facts[guid] for guid in range(1, 6)]
                    each = [sum(conditions.judge(lock, kind, target, facts, known.charts) is None for facts in alone) for lock, kind, target in locks]
                self.assertEqual(counted, each)
                return counted, read.call_count

            goals._KEPT.clear()
            counted, read = agree()
            # Of every kind of answer, not all alike.
            self.assertGreater(len(set(counted)), 3)
            self.assertEqual(read, 1)
            # The next page has what this one worked out, and reads no best.
            self.assertEqual(agree(), (counted, 0))
            # With another level, another currency and another quest done too: those are none of it.
            inst.put("UPDATE PlayerState SET exp = exp + ?, mpoint = mpoint + 5000", [(400000,)])
            self.assertEqual(agree()[1], 0)
            # One has played, one was reset: theirs are read, and the others' stay.
            for change, of in (("UPDATE Play SET plays = plays + 1, clears = clears + 1, grade = 'S', score = 990000, judgement = 995, isAllCombo = 'Y' WHERE user_id = ?", 1),
                               ("DELETE FROM Play WHERE user_id = ?", 2), ("UPDATE Play SET plays = plays + 40 WHERE user_id = ?", 3),
                               ("UPDATE Play SET plays = plays + 1, counted = '[]' WHERE user_id = ?", 1)):
                inst.put(change, [(of,)])
                before, (counted, read) = counted, agree()
                self.assertEqual(read, 1, change)
            self.assertNotEqual(counted, before)
            # So too where more have played than are read by name, and for a rule that nobody asked before.
            with mock.patch.object(goals, "BY_NAME", 1):
                inst.put("UPDATE Play SET plays = plays + 1, grade = 'F', clears = 0 WHERE user_id <= ?", [(3,)])
                self.assertEqual(agree()[1], 1)
            new = [({"mode": "any", "rules": [{"type": "record", "what": "score", "value": 700000, "count": 2}], "keep_played": 0, "from_at": None, "until_at": None}, "song", 3)]
            inst.put("UPDATE Play SET plays = plays + 1 WHERE user_id = ?", [(5,)])
            agree(wanted + new)
            self.assertEqual(agree(wanted + new)[1], 0)

    def test_a_number_that_would_take_long_is_left_to_come(self):
        with Server() as inst:
            for guid in range(1, 6):
                for song in range(1, guid + 1):
                    inst.play(guid, song * 10, "B", 800000, 810)
            record = lambda count: ({"mode": "any", "rules": [{"type": "record", "what": "clear", "count": count}], "keep_played": 0, "from_at": None, "until_at": None}, "song", 1)
            level = ({"mode": "any", "rules": [{"type": "level", "value": 1}], "keep_played": 0, "from_at": None, "until_at": None}, "song", 2)

            def asked(locks_, wait):
                with admin.core.db() as con:
                    return goals.Everyone(con, goals.Known(con)).open_for(locks_, wait)

            # Fifteen best plays in all: read while a page waits where that many may be, and else only what hangs on none of them is said.
            with mock.patch.dict(goals._KEPT, clear=True), mock.patch.object(goals, "AT_ONCE", 15):
                self.assertEqual(asked([record(3), level], False), [3, 5])
            with mock.patch.dict(goals._KEPT, clear=True), mock.patch.object(goals, "AT_ONCE", 14):
                self.assertEqual(asked([record(3), level], False), [None, 5])
                # Worked out once, it is there with the next page; another condition's is not.
                self.assertEqual(asked([record(3), level], True), [3, 5])
                self.assertEqual(asked([record(3), record(2)], False), [3, None])
                # One player played: only theirs are read again, and the page has the number at once. (A page without locks in between takes nothing of it.)
                inst.play(1, 20, "B", 800000, 810)
                inst.play(1, 30, "B", 800000, 810)
                self.assertEqual(asked([level], False), [5])
                self.assertEqual(asked([record(3)], False), [4])
                with admin.core.db() as con:
                    everyone = goals.Everyone(con, goals.Known(con))
                    self.assertEqual((everyone.open_for_all([record(3), level], False), everyone.open_for_all([record(2), level], False)), (4, None))
                    self.assertEqual((everyone.open_for_all([record(2), level]), everyone.open_for_all([], False)), (5, 5))

    def test_pages_made_beside_each_other_keep_what_they_worked_out(self):
        with Server() as inst, mock.patch.dict(goals._KEPT, clear=True):
            for guid in range(1, 4):
                inst.play(guid, 10, "B", 800000, 810)
            with admin.core.db() as con:
                one, other = goals.Everyone(con, goals.Known(con)), goals.Everyone(con, goals.Known(con))
                for everyone in (one, other):
                    everyone.recall()
            # The other page knows a player more, who joined in between.
            other.facts[99], other.sums[99], other.players[99] = other.facts[1], other.sums[1], "New"
            beside = threading.Thread(target=other.keep)

            class Players(dict):
                """One page's players: as it looks through what is kept for those who are none, the other page keeps its own."""

                def __contains__(self, guid):
                    if not beside.ident:
                        beside.start()
                        beside.join(0.3)
                    return dict.__contains__(self, guid)

            one.players = Players(one.players)
            one.keep()
            beside.join(5)
            self.assertFalse(beside.is_alive())
            self.assertEqual(set(goals._KEPT), set(other.facts))

    def test_the_achievements_a_lock_asks_for(self):
        with Server() as inst:
            inst.level(1, 20)
            inst.play(1, 10, "C")
            inst.play(1, 11, "F", combo="Y")
            inst.play(1, 12, "B", plays=50)
            # Stored by plays that count, and by saves no START began.
            inst.put("INSERT INTO AchievementDate (user_id, achievement_id, earned_at, counted) VALUES (1, ?, 1, ?)", [(35, 1), (34, 0)])
            with admin.core.db() as con:
                everyone = goals.Everyone(con, goals.Known(con))
                held = everyone.facts[1].get("achievements")
                # Level 10 and 20, a clear in 2 LINE (a failed one in 3 LINE is none), an all combo, fifty clears in one difficulty, the stored one.
                self.assertEqual({1, 2, 11, 13, 25, 35} - held, set())
                self.assertEqual({3, 12, 14, 24, 34} & held, set())
                # A new player of this server has what the server starts with.
                self.assertIn(10, everyone.facts[5].get("achievements"))

    def test_a_best_of_no_started_play_opens_nothing(self):
        with Server() as inst:
            # The best of one is another play's than the one that counts; of two no play counts at all.
            for guid, counted, plays in ((1, None, 2), (2, '["B",800000,810,false,false]', 1), (3, "[]", 0)):
                inst.play(guid, 10, "S", 1000000, 990, combo="Y", plays=plays or 1)
                inst.put("UPDATE Play SET counted = ?, plays = ?, clears = ? WHERE user_id = ?", [(counted, plays, plays, guid)])

            def opened(rule, keep=0):
                with admin.core.db() as con:
                    return goals.Everyone(con, goals.Known(con)).open_for([({"mode": "any", "rules": [rule], "keep_played": keep, "from_at": None, "until_at": None}, "song", 1)])[0]

            self.assertEqual([opened({"type": "record", "what": "grade", "value": rank}) for rank in "SB"], [1, 2])
            self.assertEqual([opened({"type": "record", "what": "all_combo"}), opened({"type": "record", "what": "clear"})], [1, 2])
            self.assertEqual([opened({"type": "plays", "value": n}) for n in (1, 2, 3)], [2, 1, 0])
            # Who has played it keeps it: by a play that counts.
            self.assertEqual((opened({"type": "nobody"}, 1), opened({"type": "nobody"})), (2, 0))
            # An achievement likewise: an all combo, a clear in 2 LINE.
            self.assertEqual([opened({"type": "achievement", "value": n}) for n in (13, 11)], [1, 2])

    def test_one_lock_on_many_things_and_off_again(self):
        with Server() as inst:
            inst.level(1, 5)
            every = [{"kind": "song", "id": s["song_id"]} for s in SONGS]
            self.assertEqual(locks.save(every, {"rules": [{"type": "level", "value": "20"}]}), 30)
            # Changed on two of them, as a form sends it: numbers in words, a day in the server's time.
            self.assertEqual(locks.save(["song:1", "song:2"], {"rules": [{"type": "max", "value": "1,000"}, {"type": "nobody"}], "mode": "any", "keep_played": False, "until": "2036-12-24T18:00"}), 2)
            found = {(i["kind"], i["id"]): i for i in locks.listed()["items"]}
            self.assertEqual((found["song", 1]["rules"], found["song", 1]["keep_played"], found["song", 1]["until"]),
                             ([{"type": "max", "value": 1000}], False, int(time.mktime((2036, 12, 24, 18, 0, 0, 0, 0, -1)))))
            self.assertEqual((found["song", 3]["line"]["ko"], found["song", 3]["says"]["ko"], found["song", 3]["open"]), ("레벨 20", "레벨 20부터 열립니다.", 4))
            # A hidden song's lock is kept and listed like any other.
            self.assertFalse(found["song", 30]["gone"])
            self.assertEqual(noted(), [("locks:save", "Made 1, Made 2, Made 3 +27: Level 20", None), ("locks:save", "Made 1, Made 2: 1,000 MAX POINT", None)])
            self.assertEqual(locks.remove(["song:1", "song:1", "item:5"]), 1)
            self.assertEqual(locks.remove(), 29)
            self.assertEqual(locks.remove(), 0)
            self.assertEqual(locks.listed()["counts"], {"song": 0, "chart": 0, "item": 0})

    def test_what_cannot_be_kept_says_why_in_the_pages_language(self):
        with Server():
            e = self.refused("bad_level", locks.save, ["song:1"], {"rules": [{"type": "level", "value": 0}]})
            self.assertEqual(e.sentence(), "A level is from 1 to 99.")
            e = self.refused("bad_no_chart", locks.save, ["song:1"], {"rules": [{"type": "record", "stars": 10, "count": 20}]})
            self.assertEqual(e.sentence(), "Songs of that kind to play here: 9.")
            # Numbers no quest, song or achievement can have are said like those that are not there.
            for rule, code, said in (({"type": "quest", "value": 0}, "bad_quest", "There is no quest 0."), ({"type": "achievement", "value": -1}, "bad_achievement", "This server gives no achievement -1."),
                                     ({"type": "plays", "value": 5, "song": 10 ** 12}, "bad_song", "There is no song 1000000000000 to play."), ({"type": "quest", "value": "the first one there ever was"}, "bad_quest", "There is no quest the first one there."),
                                     ({"type": "quest"}, "bad_quest", "Its number is missing.")):
                self.assertEqual(self.refused(code, locks.save, ["song:1"], {"rules": [rule]}).sentence(), said)
            # Every code a check gives has its words, in both languages with the same figures.
            for code, key in goals.BAD.items():
                for lang in ("en", "ko"):
                    with mock.patch.object(admin.core, "lang", lambda lang=lang: lang):
                        said = goals.bad_words(conditions.BadRule(code, low=1, high=9, have=2, id=3)).sentence()
                    self.assertNotIn("{", said, (code, key))
            self.refused("target_not_found", locks.save, ["item:1"], {"rules": [{"type": "nobody"}]})
            self.refused("bad_target", locks.save, [], {"rules": [{"type": "nobody"}]})
            self.refused("bad_until", locks.save, ["song:1"], {"rules": [{"type": "nobody"}], "from": "2036-01-02 00:00", "until": "2036-01-01 00:00"})

    def test_a_day_outside_the_locks_own_time(self):
        with Server():
            def on(day, **more):
                return {"rules": [{"type": "date", "value": day}, {"type": "level", "value": 20}], **more}
            # It would end, or have opened, before the day could count: said at the end, and at the day.
            e = self.refused("bad_until", locks.save, ["song:1"], on("2036-12-24 18:00", until="2036-12-11 18:00"))
            self.assertEqual(e.sentence(), "The end is before the date it opens on.")
            self.refused("bad_until", locks.preview, on("2036-12-24 18:00", until="2036-12-11 18:00", mode="all"), ["song:1"])
            e = self.refused("bad_date", locks.save, ["song:1"], on("2036-12-24 18:00", **{"from": "2036-12-25 00:00"}))
            self.assertEqual(e.sentence(), "The date it opens on is before the lock begins.")
            self.assertEqual(locks.save(["song:1"], on("2036-12-24 18:00", **{"from": "2036-12-01", "until": "2037-01-01"})), 1)

    def test_one_number_for_what_is_locked_together(self):
        with Server() as inst:
            for guid in (1, 2, 3, 4):
                inst.level(guid, 20 if guid < 3 else 5)
            inst.level(5, 5)
            # Player 4 has played song 2 and keeps it: each song has its own number, the two together the one both are open for.
            inst.play(4, 20)
            lock = {"rules": [{"type": "level", "value": 20}]}
            self.assertEqual([locks.preview(lock, [one])["open"] for one in ("song:1", "song:2")], [2, 3])
            self.assertEqual(locks.preview(lock, ["song:1", "song:2"])["open"], 2)
            self.assertEqual(locks.preview({**lock, "keep_played": False}, ["song:2"])["open"], 2)
            locks.save(["song:1", "song:2"], lock)
            self.assertEqual([i["open"] for i in locks.listed()["items"]], [2, 3])

    def test_a_lock_nobody_can_open(self):
        with Server() as inst:
            quest, other = (quests.save(None, {"goals": [{"what": "clear", "count": n}]})["id"] for n in (1, 2))
            by = {"type": "quest", "value": quest}
            locks.save(["song:1"], {"rules": [by]})
            locks.save(["song:2"], {"rules": [by, {"type": "level", "value": 99}]})
            locks.save(["song:3"], {"rules": [by, {"type": "level", "value": 99}], "mode": "all"})
            locks.save(["song:4"], {"rules": [by], "until": "2036-01-01"})
            locks.save(["song:5"], {"rules": [{"type": "nobody"}]})
            # One that waits for a gift nobody gives: said before it is kept, and in the list.
            self.assertTrue(locks.preview({"rules": [{"type": "given"}]}, ["song:6"])["closed_for_good"])
            locks.save(["song:6"], {"rules": [{"type": "given"}]})

            def lost():
                return [i["id"] for i in locks.listed()["items"] if i["closed_for_good"]]
            self.assertEqual(lost(), [6])
            # A mail with a time to come gives it, until that is not sent any more.
            mail = mails.send({"line": {"en": "Later"}, "gift": {"type": "song", "value": 6}, "from": int(time.time()) + 3600})["id"]
            self.assertEqual((lost(), locks.preview({"rules": [{"type": "given"}]}, ["song:6"])["closed_for_good"]), ([], False))
            mails.withdraw(mail)
            self.assertEqual(lost(), [6])
            # Off, over, deleted: the same. Closed on purpose, with an end, or with another way: not lost.
            quests.save(other, {"gifts": [{"type": "song", "value": 6}]})
            quests.save(quest, {"on": False})
            self.assertEqual(lost(), [1, 3])
            quests.save(quest, {"on": True})
            self.assertEqual(lost(), [])
            inst.put("UPDATE Quest SET until_at = 5 WHERE id = ?", [(quest,)])
            self.assertEqual(lost(), [1, 3])
            quests.delete(quest)
            self.assertEqual(lost(), [1, 3])

    def test_what_a_quest_opens(self):
        with Server():
            one, two = (quests.save(None, {"goals": [{"what": "clear", "count": n}], "gifts": gifts})["id"] for n, gifts in ((1, [{"type": "song", "value": 4}, {"type": "song", "value": 9}]), (2, [])))
            locks.save(["song:1"], {"rules": [{"type": "quest", "value": one}]})
            locks.save(["chart:20"], {"rules": [{"type": "quest", "value": one}, {"type": "level", "value": 20}]})
            locks.save(["item:90001"], {"rules": [{"type": "quest", "value": one}, {"type": "quest", "value": two}]})
            locks.save(["song:4"], {"rules": [{"type": "given"}]})
            game_place = next(p for p in quests.listed()["places"] if p["place"] == "game")

            def opens(of):
                return [(i["kind"], i["id"], i["only"]) for i in of["opens"]]
            first, second = game_place["quests"]
            # By a lock that asks for it, and by its gift; song 9 is open to everybody.
            self.assertEqual(opens(first), [("chart", 20, False), ("item", 90001, False), ("song", 1, True), ("song", 4, True)])
            self.assertEqual(opens(second), [("item", 90001, False)])
            self.assertEqual(first["opens"][0]["name"]["en"], "Made 2 2 LINE HARD")
            # The place's quests together are the item's only way.
            self.assertEqual(opens(game_place), [("chart", 20, False), ("item", 90001, True), ("song", 1, True), ("song", 4, True)])
            self.assertEqual([p["opens"] for p in quests.listed()["places"] if p["place"] != "game"], [[], []])

    def test_two_admins_at_once(self):
        with Server():
            level = {"rules": [{"type": "level", "value": 20}]}

            def version(kind="song", number=1):
                return next((i["version"] for i in locks.listed()["items"] if (i["kind"], i["id"]) == (kind, number)), "")

            def target(seen, number=1):
                return [{"kind": "song", "id": number, "if_version": seen}]
            # Nothing was there as both looked; the second save would undo the first unseen.
            self.assertEqual(locks.save(target(""), level), 1)
            e = self.refused("changed_meanwhile", locks.save, target(""), {"rules": [{"type": "nobody"}]})
            self.assertEqual((e.status, e.sentence()), (409, "Another admin changed this meanwhile, so it was left as it is."))
            seen, everything = version(), locks.listed()["version"]
            self.assertEqual(locks.save([*target(seen), "song:2"], {"rules": [{"type": "level", "value": 30}]}), 2)
            self.refused("changed_meanwhile", locks.remove, target(seen))
            self.refused("changed_meanwhile", locks.remove, None, everything)
            self.assertEqual([i["rules"][0]["value"] for i in locks.listed()["items"]], [30, 30])
            # What was locked together has one version; without one it goes as it always did.
            self.assertEqual(version(), version("song", 2))
            self.assertEqual((locks.remove(target(version())), locks.remove(None, locks.listed()["version"])), (1, 1))

            quest = quests.save(None, {"goals": [{"what": "clear"}]})
            after = quests.save(quest["id"], {"on": False, "if_version": quest["version"]})
            self.refused("changed_meanwhile", quests.save, quest["id"], {"on": True, "if_version": quest["version"]})
            self.refused("changed_meanwhile", quests.delete, quest["id"], quest["version"])
            place = quests.listed()["places"][1]
            quests.set_place("game", hour=7, if_version=place["version"])
            self.refused("changed_meanwhile", quests.set_place, "game", None, None, 8, place["version"])
            self.refused("changed_meanwhile", quests.switch_place, "game", True, place["version"])
            quests.delete(quest["id"], after["version"])
            # Deleted since: said so, where a number alone is none there is.
            self.assertEqual(self.refused("changed_meanwhile", quests.save, quest["id"], {"on": True, "if_version": after["version"]}).sentence(), "Another admin deleted this meanwhile.")
            self.refused("quest_not_found", quests.save, quest["id"], {"on": True})

    def test_two_admins_at_one_mail(self):
        with Server():
            mail = mails.send({"line": {"en": "Later"}, "from": int(time.time()) + 3600})
            changed = mails.change(mail["id"], {"notice": True, "if_version": mail["version"]})
            self.refused("changed_meanwhile", mails.change, mail["id"], {"notice": False, "if_version": mail["version"]})
            self.refused("changed_meanwhile", mails.withdraw, mail["id"], mail["version"])
            mails.withdraw(mail["id"], changed["version"])
            # Taken back by the one, it is not taken from the list by the other.
            self.refused("changed_meanwhile", mails.remove, mail["id"], changed["version"])
            mails.remove(mail["id"], mails.listed()["items"][0]["version"])
            self.refused("changed_meanwhile", mails.remove, mail["id"], changed["version"])

    def test_a_lock_that_only_a_play_of_what_it_closes_would_open(self):
        with Server():
            def refused(what, rule, **more):
                return self.refused("bad_own_condition", locks.save, what, {"rules": [rule], **more}).sentence()
            self.assertEqual(refused(["song:4"], {"type": "record", "song": 4}), "Made 4 cannot be played while it is locked, so playing it cannot be its condition. Other songs that fit: 0.")
            refused(["song:4"], {"type": "record", "what": "grade", "value": "A", "song": 4}, keep_played=False)
            refused(["song:4"], {"type": "plays", "value": 5, "song": 4})
            # One of several is named, and what is only looked at is refused as it would be kept.
            self.assertTrue(refused(["song:3", "song:5", "song:4"], {"type": "record", "song": 5}).startswith("Made 5 cannot"))
            self.refused("bad_own_condition", locks.preview, {"rules": [{"type": "level", "value": 3}, {"type": "plays", "value": 1, "song": 4}]}, ["song:4"])
            # So many songs that it would have to be one of them: nine are of ten stars, song 9 among them.
            ten = {"type": "record", "stars": 10, "count": 9}
            self.assertTrue(refused(["song:9"], ten).endswith("Other songs that fit: 8."))
            self.assertEqual(locks.save(["song:9"], {**{"rules": [dict(ten, count=8)]}}), 1)
            self.assertEqual(locks.save(["song:1"], {"rules": [ten]}), 1)
            # A chart's song has others, until what is asked is that very one.
            self.assertEqual(locks.save(["chart:40"], {"rules": [{"type": "record", "song": 4}, {"type": "plays", "value": 5, "song": 4}]}), 1)
            self.assertTrue(refused(["chart:40"], {"type": "record", "song": 4, "line": 3}).startswith("Made 4 2 LINE EASY cannot"))
            self.assertEqual(locks.save(["chart:41"], {"rules": [{"type": "record", "song": 4, "line": 3}]}), 1)
            # An item is never in the way of a play.
            self.assertEqual(locks.save(["item:90001"], {"rules": [{"type": "record", "song": 4}]}), 1)
            with mock.patch.object(locks, "lang", lambda: "ko"), mock.patch.object(admin.core, "lang", lambda: "ko"):
                self.assertEqual(refused(["song:4"], {"type": "record", "song": 4}), "Made 4: 잠긴 동안에는 플레이할 수 없어 자기 자신의 조건이 될 수 없습니다. 조건에 맞는 다른 곡은 0곡입니다.")

    def test_a_lock_with_which_something_could_never_be_opened(self):
        def asks(song, **more):
            return {"rules": [{"type": "record", "what": "clear", "song": song}], **more}
        nobody, soon = {"rules": [{"type": "nobody"}]}, int(time.time()) + 3600

        def refused(what, sent):
            for work in (lambda: locks.save(what, sent), lambda: locks.preview(sent, what)):
                said = self.refused("bad_own_condition", work).sentence()
            return said
        with Server() as inst:
            # Two songs that ask for each other, then three; what the new lock is on is named first.
            locks.save(["song:1"], asks(3))
            self.assertEqual(refused(["song:3"], asks(1)), "With this condition nobody could ever open: Made 3, Made 1.")
            locks.save(["song:3"], asks(4))
            self.assertEqual(refused(["song:4"], asks(1)), "With this condition nobody could ever open: Made 4, Made 1, Made 3.")
            # Behind those a whole song of others: the first three, and how many more.
            locks.save(["song:5", "song:6", "chart:71"], asks(1))
            self.assertEqual(refused(["song:4"], asks(1)), "With this condition nobody could ever open: Made 4, Made 1, Made 3 and 3 more.")
            with mock.patch.object(locks, "lang", lambda: "ko"), mock.patch.object(admin.core, "lang", lambda: "ko"):
                self.assertEqual(refused(["song:4"], asks(1)), "이 조건으로는 아무도 열 수 없게 됩니다: Made 4, Made 1, Made 3 외 3개")
            # Opened for nobody it is meant so, and what asks for it is named alone.
            self.assertEqual(refused(["song:4"], nobody), "With this condition nobody could ever open: Made 1, Made 3, Made 5 and 2 more.")
            self.assertEqual(locks.save(["song:8"], nobody), 1)
            # With another way out of it all is well: a price, the owner's gift, a day, an end of it.
            for way in ({"type": "max", "value": 500}, {"type": "date", "value": soon}, {"type": "achievement", "value": 1}):
                self.assertEqual(locks.save(["song:4"], {"rules": [*asks(1)["rules"], way]}), 1)
            self.assertEqual(locks.save(["song:4"], {"rules": [{"type": "given"}]}), 1)
            self.assertEqual(locks.save(["song:4"], asks(1, until=soon)), 1)
            refused(["song:4"], asks(1))
            # One that begins later closes as well, then.
            refused(["song:4"], {**asks(1), "from": soon})
            # A mail that gives it, though it comes later.
            mail = mails.send({"line": {"en": "Here"}, "gift": {"type": "song", "value": 4}, "from": soon})["id"]
            self.assertEqual(locks.save(["song:4"], asks(1)), 1)
            # The mail taken back leaves them closed for good. What is so already is no reason to refuse a change of it, but opened for nobody
            # before it was meant so: a condition in its place has to be one that can hold.
            mails.withdraw(mail)
            self.assertEqual(locks.save(["song:4", "song:1"], asks(3, keep_played=False)), 2)
            self.assertEqual(locks.save(["song:4"], {"rules": [{"type": "level", "value": 5}]}), 1)
            eight = {"rules": [{"type": "quest", "value": quests.save(None, {"goals": [{"song": 8}]})["id"]}]}
            self.assertEqual(refused(["song:8"], eight), "With this condition nobody could ever open: Made 8.")
            locks.remove()
            # A quest that asks for what it is to open, and one further away.
            quest = quests.save(None, {"goals": [{"song": 9}]})["id"]
            self.assertEqual(refused(["song:9"], {"rules": [{"type": "quest", "value": quest}]}), "With this condition nobody could ever open: Made 9.")
            locks.save(["item:90001"], {"rules": [{"type": "quest", "value": quest}]})
            self.assertEqual(refused(["song:9"], nobody), "With this condition nobody could ever open: Note.")
            locks.save(["song:9"], asks(10))
            refused(["song:10"], {"rules": [{"type": "quest", "value": quest}]})
            # As many songs as are left without it.
            locks.remove()
            locks.save(["song:11"], {"rules": [{"type": "record", "what": "clear", "count": 28}]})
            self.assertEqual(refused(["song:12"], {"rules": [{"type": "record", "what": "clear", "count": 28}]}), "With this condition nobody could ever open: Made 12, Made 11.")
            # A level on every song: nobody begins at it, and none is left to come to it with.
            locks.remove()
            every, level = [f"song:{n}" for n in range(1, 30)], {"rules": [{"type": "level", "value": 20}]}
            game.save_settings(start_level=1)
            self.assertEqual(refused(every, level), "With this condition nobody could ever open: Made 1, Made 2, Made 3 and 26 more.")
            self.assertEqual(locks.save(every[1:], level), 28)
            game.save_settings(start_level=99)
            self.assertEqual(locks.save(every, level), 29)
            # A lock of something the server does not have any more names nothing.
            locks.remove()
            inst.put("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, changed_at, changed_by) VALUES ('song', 99, 'any', ?, 1, 1, '')", [('[{"type": "record", "what": "clear", "song": 13}]',)])
            self.assertEqual(locks.save(["song:13"], nobody), 1)

    def test_a_rule_a_lock_has_already_may_stay(self):
        """Whatever became of the quest or the song it names: only a new rule needs something that is there."""
        with Server() as inst:
            quest = quests.save(None, {"goals": [{"song": 4}]})["id"]
            rule, song, level = {"type": "quest", "value": quest}, {"type": "record", "what": "clear", "song": 5}, {"type": "level", "value": 20}
            locks.save(["song:1", "song:2"], {"rules": [rule, song]})
            locks.save(["song:3"], {"rules": [rule]})
            quests.delete(quest)
            inst.write("custom/songList.json", json.dumps([s for s in SONGS if s["song_id"] != 5]))
            # Its other rule, its time and whether those who played it keep it; and what is only looked at.
            self.assertEqual(locks.preview({"rules": [rule, song, level]}, ["song:1", "song:2"])["lock"]["rules"], [rule, song, level])
            self.assertEqual(locks.save(["song:1", "song:2"], {"rules": [rule, {**song, "song": "5"}, level], "keep_played": False, "until": int(time.time()) + 3600}), 2)
            self.assertEqual([one["rules"] for one in locks.listed()["items"]], [[rule, song, level]] * 2 + [[rule]])
            # On one that did not have it, it is new; and so it is once it was left out.
            self.refused("bad_quest_gone", locks.save, ["song:1", "song:6"], {"rules": [rule]})
            self.refused("bad_song_gone", locks.save, ["song:1", "song:3"], {"rules": [rule, song]})
            self.assertEqual(locks.save(["song:1"], {"rules": [level]}), 1)
            self.refused("bad_quest_gone", locks.save, ["song:1"], {"rules": [level, rule]})

    def test_an_end_that_is_already_past(self):
        with Server() as inst:
            nobody, gone, soon = {"rules": [{"type": "nobody"}]}, int(time.time()) - 60, int(time.time()) + 3600
            self.assertEqual(self.refused("bad_until", locks.save, ["song:1"], {**nobody, "until": gone}).sentence(), "The end is already past.")
            self.refused("bad_until", locks.preview, {**nobody, "until": "2026-01-01"}, ["song:1"])
            # One that began long ago and goes on is fine.
            self.assertEqual(locks.save(["song:1"], {**nobody, "from": "2026-01-01", "until": soon}), 1)
            self.refused("bad_until", quests.save, None, {"goals": [{}], "until": gone})
            quest = quests.save(None, {"goals": [{}], "until": soon})["id"]
            self.refused("bad_until", quests.save, quest, {"until": gone})
            # Over meanwhile: its name can be changed, with its end sent along as a form does, and it can be there again.
            inst.put("UPDATE Quest SET until_at = ? WHERE id = ?", [(gone, quest)])
            self.assertEqual(quests.save(quest, {"words": {"name": {"en": "Over"}}, "until": gone})["until"], gone)
            self.assertIsNone(quests.save(quest, {"until": None})["until"])
            # A mail whose time is past is refused at its time, whatever its days; the minute that is on is now.
            for sent in ({"from": gone}, {"from": "2026-01-01", "days": None}):
                self.assertEqual(self.refused("bad_from", mails.send, {"line": {"en": "Late"}, **sent}).sentence(), "This time is already past.")
            mail = mails.send({"line": {"en": "This minute"}, "from": gone + 30})
            self.assertEqual((mail["state"], mail["from"] >= gone + 60, mail["until"] - mail["from"]), ("on", True, 7 * 86400))

    def test_a_goal_and_a_gift_only_a_later_version_knows(self):
        with Server() as inst:
            quest, mail = quests.save(None, {"goals": [{}]})["id"], mails.send({"line": {"en": "Later"}, "gift": {"type": "q", "value": 5}})["id"]
            inst.put("UPDATE Quest SET goals = ?, gifts = ? WHERE id = ?", [('[{"what": "dance", "count": 2}]', '[{"type": "skin", "value": "red"}]', quest)])
            inst.put("UPDATE Mail SET gift = ? WHERE id = ?", [('{"type": "skin", "value": "red"}', mail)])
            there = next(q for place in quests.listed()["places"] for q in place["quests"] if q["id"] == quest)
            self.assertEqual((there["can"], there["gifts"][0]["name"]["en"], mails.listed()["items"][0]["gift"]["name"]["ko"]), (False, "skin", "skin"))

    def test_what_is_for_players_who_were_deleted(self):
        with Server() as inst:
            mail, quest = mails.send({"line": {"en": "For two"}, "who": "some", "players": [2, 4]})["id"], quests.save(None, {"goals": [{}], "who": "some", "players": [4]})["id"]
            inst.put("DELETE FROM Member WHERE id = ?", [(4,)])
            self.assertEqual(next(m for m in mails.listed()["items"] if m["id"] == mail)["players"], [{"id": 2, "name": "P2", "gone": False}, {"id": 4, "name": "Player 4", "gone": True}])
            there = {q["id"]: q["players"] for place in quests.listed()["places"] for q in place["quests"]}
            self.assertEqual(there[quest], [{"id": 4, "name": "Player 4", "gone": True}])

    def test_what_is_settled_for_one_player_goes_before_the_lock(self):
        with Server() as inst:
            inst.level(1, 5)
            locks.save(["song:1", "song:2"], {"rules": [{"type": "level", "value": 20}, {"type": "record", "what": "clear", "count": 3}], "mode": "all"})
            inst.play(1, 20, plays=2)
            first = {(i["kind"], i["id"]): i for i in locks.player_locks(1)["items"]}
            # Song 2 was played: kept open for them. Song 1: both that hold it back, the nearer first.
            self.assertEqual((first["song", 2]["state"], first["song", 2]["how"]), ("open", "rule"))
            self.assertEqual([(left["have"], left["need"]) for left in first["song", 1]["left"]], [(1, 3), (5, 20)])
            self.assertEqual(first["song", 1]["left"][1]["says"]["en"], "Level 20 (now 5)")
            locks.settle(1, ["song:1"], "open")
            locks.settle(1, ["song:3"], "closed")
            then = {(i["kind"], i["id"]): i for i in locks.player_locks(1)["items"]}
            self.assertEqual((then["song", 1]["state"], then["song", 1]["hand"]), ("open", True))
            # Closed for them alone, with no lock on it.
            self.assertEqual((then["song", 3]["state"], then["song", 3]["locked"], then["song", 3]["says"]["ko"]), ("closed", False, "잠겨 있습니다."))
            self.assertEqual(len(locks.player_locks(5)["items"]), 2)
            locks.settle(1, ["song:1", "song:3"], "rule")
            self.assertEqual([i["state"] for i in locks.player_locks(1)["items"]], ["closed", "open"])
            self.assertEqual(noted()[1:], [("player_locks:open", "P1: Made 1", 1), ("player_locks:closed", "P1: Made 3", 1), ("player_locks:rule", "P1: Made 1, Made 3", 1)])

    def test_what_was_paid_for_counts_again_after_the_hand(self):
        with Server() as inst:
            locks.save(["song:1", "song:2"], {"rules": [{"type": "max", "value": 400}], "keep_played": False})
            # As the game server keeps a purchase, and a song its rules opened.
            inst.put("INSERT INTO PlayerOpen (guid, kind, target, state, how, at) VALUES (1, 'song', ?, ?, ?, 5)", [(1, "open", "paid"), (2, "told", "rule")])

            def stand():
                return [(i["state"], i["how"], i["hand"]) for i in locks.player_locks(1)["items"]]
            self.assertEqual(stand(), [("open", "paid", False), ("closed", None, False)])
            for state in ("closed", "open"):
                locks.settle(1, ["song:1", "song:2"], state)
                self.assertEqual(stand(), [(state, "hand", True)] * 2)
                self.assertEqual([i["open"] for i in locks.listed()["items"]], [int(state == "open")] * 2)
            locks.settle(1, ["song:1", "song:2", "song:3"], "rule")
            self.assertEqual(stand(), [("open", "paid", False), ("closed", None, False)])
            # Settled over nothing and taken back, nothing is left of it.
            locks.settle(1, ["song:3"], "closed")
            locks.settle(1, ["song:3"], "rule")
            self.assertEqual(admin_db.rows(inst.db, "SELECT target, state, how, hand, at FROM PlayerOpen ORDER BY target"), [(1, "open", "paid", "", 5), (2, "told", "rule", "", 5)])

    def test_a_charts_price_is_the_owners_over_the_clients(self):
        with Server():
            self.assertEqual([(p["chart"], p["price"], p["own"]) for p in locks.prices()], [(11, 300, False)])
            locks.set_price([11, 12], "1,500")
            self.assertEqual([(p["chart"], p["price"], p["own"]) for p in locks.prices()], [(11, 1500, True), (12, 1500, True)])
            # Nothing for the one the client's own table charges for; the other as the client has it.
            locks.set_price([11], 0)
            locks.set_price([12], None)
            self.assertEqual([(p["chart"], p["price"], p["own"]) for p in locks.prices()], [(11, 0, True)])

    def test_what_a_chart_cost_before_is_kept_for_the_games_that_show_it(self):
        def rows():
            return {chart: (point, at, json.loads(former)) for chart, point, at, former in admin_db.rows(inst.db, "SELECT pattern_id, point, changed_at, former FROM ChartPrice")}

        with Server() as inst:
            before = int(time.time())
            locks.set_price([11, 12], 100)
            first = rows()[11][1]
            self.assertGreaterEqual(first, before)
            self.assertEqual(rows(), {11: (100, first, []), 12: (100, first, [])})
            # A change in the same second has a higher number all the same; one to what it is already is none.
            locks.set_price([11], 5000)
            locks.set_price([11], 5000)
            locks.set_price([12], None)
            second, third = rows()[11][1], rows()[12][1]
            self.assertTrue(first < second < third)
            self.assertEqual(rows(), {11: (5000, second, [[first, 100]]), 12: (None, third, [[first, 100]])})
            # The client's own already: nothing to keep.
            locks.set_price([11], None)
            locks.set_price([12], None)
            self.assertEqual((rows()[12][1], rows()[11][2]), (third, [[second, 5000], [first, 100]]))
            # More than are kept: the rest is marked as not known.
            for price in range(1, 20):
                locks.set_price([11], price)
            point, _, former = rows()[11]
            self.assertEqual((point, len(former), [p for _, p in former]), (19, locks.FORMER_PRICES, [18, 17, 16, 15, 14, 13, 12, 11, 10, -1]))
            self.assertEqual(former[-1], [0, -1])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class QuestsTest(unittest.TestCase):
    def place(self, place):
        return next(p for p in quests.listed()["places"] if p["place"] == place)

    def test_a_ready_made_line_beside_the_owners_own_quests(self):
        with Server() as inst:
            own = quests.save(None, {"place": "game", "goals": [{"what": "clear"}], "gifts": [{"type": "max", "value": 500}], "words": {"name": {"ko": "몸풀기"}}})
            self.assertEqual((own["name"], own["set"], own["on"]), ({"ko": "몸풀기", "en": "몸풀기"}, None, True))
            quests.switch_set("daily", True)
            game_place = self.place("game")
            self.assertEqual([(q["set"], q["on"]) for q in game_place["quests"]][:2], [(None, True), ("daily", True)])
            first = [q["id"] for q in game_place["quests"]]
            # On twice is on once; off and on again are the same quests, with what players did of them.
            quests.switch_set("daily", True)
            quests.switch_set("daily", False)
            self.assertEqual([q["on"] for q in self.place("game")["quests"]], [True] + [False] * (len(first) - 1))
            quests.switch_set("daily", True)
            self.assertEqual([q["id"] for q in self.place("game")["quests"]], first)
            # A line of another place's is its own; one of the same place takes the first one's turn.
            quests.switch_set("weekly", True)
            self.assertTrue(all(q["on"] for q in self.place("game")["quests"]))
            same = [key for key, ready in conditions.book()["sets"].items() if ready["place"] == "level"]
            for key in same[:1]:
                with mock.patch.dict(conditions.book()["sets"], {"other": {**conditions.book()["sets"][key], "place": "game"}}), mock.patch.object(quests.game, "settings", lambda con: {"start_level": 1}):
                    quests.switch_set("other", True)
                    on = {q["set"] for q in self.place("game")["quests"] if q["on"]}
                self.assertEqual(on, {None, "other"})
            self.assertEqual([what for what, _, _ in noted()][:4], ["quests:add", "quests:set-on", "quests:set-off", "quests:set-on"])

    def test_a_ready_made_line_off_and_on_is_as_it_was(self):
        def line():
            return [(q["id"], q["on"]) for q in self.place("game")["quests"]]

        def rule():
            return [self.place("game")[part] for part in ("each", "day", "hour")]
        with Server():
            quests.set_place("game", day=5, hour=20)
            quests.switch_set("steps", True)
            self.assertEqual(rule(), ["done", 5, 20])
            ids = [q for q, _ in line()]
            # One made the owner's own, one turned off, one deleted, and the next one each week.
            quests.save(ids[1], {"gifts": [{"type": "max", "value": 7}]})
            quests.save(ids[2], {"on": False})
            quests.delete(ids[3])
            quests.set_place("game", each="week")
            was = line()
            quests.switch_set("steps", False)
            self.assertEqual([q for q, on in line() if on], [ids[1]])
            quests.switch_set("steps", True)
            self.assertEqual((line(), rule()), (was, ["week", 5, 20]))
            # Again while it is on: nothing at all.
            before = noted()
            quests.switch_set("steps", True)
            self.assertEqual((line(), rule(), noted()), (was, ["week", 5, 20], before))
            # Another line takes its turn with a rule of its own, and gives it back.
            quests.switch_set("daily", True)
            self.assertEqual((rule(), [q["set"] for q in self.place("game")["quests"] if q["on"]]), (["day", 5, 20], [None, "daily"]))
            quests.switch_set("steps", True)
            self.assertEqual((line()[:len(was)], rule()), (was, ["week", 5, 20]))
            # Turned off and one of it on by itself: the line is on again with the rest.
            quests.switch_set("steps", False)
            quests.save(ids[0], {"on": True})
            quests.switch_set("steps", True)
            self.assertEqual(line()[:len(was)], was)
            # Each of them off one by one, then the line on: all of it. With none left of it, it begins anew.
            for q in self.place("game")["quests"]:
                if q["set"] == "steps":
                    quests.save(q["id"], {"on": False})
            quests.switch_set("steps", True)
            self.assertTrue(all(q["on"] for q in self.place("game")["quests"] if q["set"] == "steps"))
            for q in self.place("game")["quests"]:
                if q["set"] == "steps":
                    quests.delete(q["id"])
            quests.switch_set("steps", True)
            self.assertEqual(sum(q["set"] == "steps" for q in self.place("game")["quests"]), len(conditions.book()["sets"]["steps"]["quests"]))

    def test_the_licences_start_above_the_level_players_start_at(self):
        with Server():
            found = {s["key"]: s for s in quests.listed()["sets"]}
            self.assertEqual((found["licences"]["why"], found["licences"]["n"], found["licences"]["start_level"]), ("level", 0, 99))
            with self.assertRaises(Refused) as e:
                quests.switch_set("licences", True)
            self.assertEqual((e.exception.code, e.exception.sentence()), ("set_not_for_here", "New players start at level 99: no licence is above it."))
            game.save_settings(start_level=30)
            every = len(conditions.book()["sets"]["licences"]["quests"])
            found = {s["key"]: s for s in quests.listed()["sets"]}
            self.assertTrue(0 < found["licences"]["n"] < every)
            quests.switch_set("licences", True)
            self.assertTrue(all(q["level"] > 30 for q in self.place("level")["quests"]))
            # New players begin lower later: those below are put in, the others are there once.
            game.save_settings(start_level=1)
            quests.switch_set("licences", False)
            quests.switch_set("licences", True)
            self.assertEqual(sorted(q["level"] for q in self.place("level")["quests"]), [q["level"] for q in conditions.book()["sets"]["licences"]["quests"]])

    def test_a_quest_that_changes_is_the_owners_own(self):
        with Server():
            quests.switch_set("daily", True)
            ready = self.place("game")["quests"][0]
            # Off and on is no change of it; another gift is.
            self.assertEqual(quests.save(ready["id"], {"on": False})["set"], "daily")
            changed = quests.save(ready["id"], {"gifts": [{"type": "item", "value": 90001}], "on": True})
            self.assertEqual((changed["set"], changed["gifts"][0]["name"], changed["goals"]), (None, {"ko": "노트", "en": "Note"}, ready["goals"]))
            # To another place: at the end of its line, with a level where the place has them.
            moved = quests.save(ready["id"], {"place": "level"})
            self.assertEqual((moved["place"], moved["pos"], moved["level"]), ("level", 0, 1))
            # The answer can be sent back as it came.
            again = quests.save(ready["id"], {"goals": moved["goals"], "gifts": moved["gifts"], "words": moved["words"]})
            self.assertEqual(again, moved)

    def test_a_quest_changed_while_a_player_is_at_it(self):
        with Server() as inst:
            quest = quests.save(None, {"goals": [{"what": "play", "count": 5}, {"what": "clear", "count": 4, "different": True}], "gifts": []})["id"]
            # As the game server keeps it with a play.
            inst.put("INSERT INTO PlayerQuest (guid, quest_id, round, counts, changed_at) VALUES (1, ?, ?, ?, 1)",
                     [(quest, quests.lines(con, goals.Known(con))["game"]["round"]["id"], json.dumps({"play": 4, "songs: clear": [1, 2, 3]})) for con in [sqlite3.connect(inst.db)]])

            def far():
                return [(c["have"], c["need"]) for c in quests.player_quests(1)["now"][0]["counts"]]
            self.assertEqual(far(), [(4, 5), (3, 4)])
            # Lower targets, the other way round and without "different", and another goal before them.
            quests.save(quest, {"goals": [{"what": "clear", "count": 5}, {"what": "play", "count": 3}]})
            self.assertEqual(far(), [(3, 5), (3, 3)])
            quests.save(quest, {"goals": [{"what": "all_combo", "count": 2}, {"what": "play", "count": 5}]})
            self.assertEqual(far(), [(0, 2), (4, 5)])

    def test_a_deleted_quest_leaves_what_was_done(self):
        with Server() as inst:
            quest = quests.save(None, {"goals": [{"what": "clear"}], "words": {"name": {"en": "Warm up"}}})["id"]
            locks.save(["song:1"], {"rules": [{"type": "quest", "value": quest}], "keep_played": False})
            inst.put("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (?, ?, 0, '{\"clear\": 1}', ?, 1)", [(1, quest, 5), (2, quest, None)])
            self.assertEqual([(i["open"], i["quest_gone"]) for i in locks.listed()["items"]], [(1, False)])
            quests.delete(quest)
            # Who had done it has the song; the list says that nobody else will by this lock.
            found = locks.listed()["items"][0]
            self.assertEqual((found["open"], found["quest_gone"], found["line"]["en"]), (1, True, "A deleted quest (opens it no more)"))
            self.assertEqual(admin_db.rows(inst.db, "SELECT guid FROM PlayerQuest"), [(1,)])
            self.assertEqual([(q["quest"], q["name"]) for q in quests.player_quests(1)["finished"]], [(quest, None)])
            self.assertEqual(locks.player_locks(2)["items"][0]["says"]["en"], "The quest that opened this is gone:\nit can no longer be opened.")

    def test_a_number_goes_to_one_quest_and_one_mail_alone(self):
        with Server() as inst:
            first = [quests.save(None, {"goals": [{"what": "clear"}]})["id"] for _ in range(2)]
            for number in first:
                quests.delete(number)
            self.assertEqual(quests.save(None, {"goals": [{"what": "clear"}]})["id"], first[-1] + 1)
            # A ready-made line's numbers go on from there, one each.
            quests.switch_set("daily", True)
            numbers = [q["id"] for q in self.place("game")["quests"]]
            self.assertEqual(numbers, list(range(first[-1] + 1, first[-1] + 1 + len(numbers))))
            mail = mails.send({"line": {"en": "Hello"}})["id"]
            inst.put("DELETE FROM Mail WHERE id = ?", [(mail,)])
            self.assertEqual(mails.send({"line": {"en": "Hello again"}})["id"], mail + 1)

    def test_a_quest_nobody_can_finish_here_stands_aside(self):
        with Server() as inst:
            quest = quests.save(None, {"goals": [{"song": 4}]})
            after = quests.save(None, {"goals": [{"song": 5}]})
            self.assertEqual((self.place("game")["now"], quest["can"]), (quest["id"], True))
            # The song is hidden after: the line goes on with the next one.
            inst.write("custom/songList.json", json.dumps([dict(s, hidden_yn="Y") if s["song_id"] == 4 else s for s in SONGS]))
            found = self.place("game")
            self.assertEqual([q["can"] for q in found["quests"]], [False, True])
            self.assertEqual(found["now"], after["id"])

    def test_a_quest_that_alone_opens_what_it_asks_for(self):
        with Server():
            locks.save(["song:4"], {"rules": [{"type": "given"}]})
            with self.assertRaises(Refused) as e:
                quests.save(None, {"goals": [{"what": "clear"}, {"song": 4}], "gifts": [{"type": "song", "value": 4}]})
            self.assertEqual((e.exception.code, e.exception.sentence()), ("bad_own_way", "Clear 'Made 4': only this quest opens that song, so nobody could do it."))
            # The owner may give it by name, so a quest that does not give it can ask for it; its gift makes it the only way.
            quest = quests.save(None, {"goals": [{"song": 4}]})
            self.assertTrue(quest["can"])
            with self.assertRaises(Refused):
                quests.save(quest["id"], {"gifts": [{"type": "song", "value": 4}]})
            # Another way there is: a quest of two goals that gives it too.
            other = quests.save(None, {"goals": [{"song": 5}], "gifts": [{"type": "song", "value": 4}]})
            self.assertTrue(quests.save(quest["id"], {"gifts": [{"type": "song", "value": 4}]})["can"])
            # With that one deleted nobody can do it: it stands aside, the line goes on, and turning it off and on is as before.
            quests.delete(other["id"])
            last = quests.save(None, {"goals": [{"song": 6}]})
            found = self.place("game")
            self.assertEqual(([q["can"] for q in found["quests"]], found["now"]), ([False, True], last["id"]))
            self.assertFalse(quests.save(quest["id"], {"on": True})["can"])
            # A song closed for everybody afterwards, and open again.
            locks.save(["song:6"], {"rules": [{"type": "nobody"}]})
            self.assertEqual([q["can"] for q in self.place("game")["quests"]], [False, False])
            locks.remove()
            self.assertEqual([q["can"] for q in self.place("game")["quests"]], [True, True])

    def test_what_is_no_quest_and_no_order_says_why(self):
        def said(code, work, *args):
            with self.assertRaises(Refused) as caught:
                work(*args)
            self.assertEqual(caught.exception.code, code)
            return caught.exception.sentence()
        with Server():
            ids = [quests.save(None, {"goals": [{"what": "clear"}]})["id"] for _ in range(4)]
            for wanted, words in ((ids[1:3], f"The order is of every quest of the place. Missing: {ids[0]}, {ids[3]}."), ([*ids, 99], "The place has no quest of these numbers: 99."),
                                  ([*ids, ids[0]], f"These are there twice: {ids[0]}."), ([], f"The order is of every quest of the place. Missing: {', '.join(map(str, ids))}.")):
                self.assertEqual(said("stale", quests.order, "game", wanted), words)
            # A level where there are none was kept nowhere; null is what every other place's quest has.
            self.assertEqual(said("bad_level", quests.save, ids[0], {"level": 5}), "Only a quest of the place level has a level.")
            self.assertEqual(said("bad_level", quests.save, None, {"goals": [{"what": "clear"}], "level": 5}), "Only a quest of the place level has a level.")
            self.assertIsNone(quests.save(ids[0], {"level": None})["level"])
            self.assertEqual(quests.save(ids[0], {"place": "level", "level": 5})["level"], 5)
            self.assertIsNone(quests.save(ids[0], {"place": "game"})["level"])
            # A name is a row of the game's list; the text has room.
            self.assertEqual(said("bad_name", quests.save, ids[0], {"words": {"name": {"en": "Two\nlines"}}}), "It is one line in the game's list.")
            self.assertEqual(quests.save(ids[0], {"words": {"name": {"en": " One\n"}, "text": {"en": "Two\nlines"}}})["text"]["en"], "Two\nlines")

    def test_order_rule_and_what_they_begin_anew(self):
        with Server() as inst:
            ids = [quests.save(None, {"goals": [{"count": n}]})["id"] for n in (1, 2, 3)]
            inst.put("INSERT INTO GameSetting (name, value) VALUES (?, ?)", [("quest_turn_game", json.dumps({"number": 1, "quest": ids[0], "pos": 0}))])
            quests.order("game", ids[::-1])
            self.assertEqual([q["id"] for q in self.place("game")["quests"]], ids[::-1])
            self.assertEqual(quests.set_place("game", "day"), {"each": "day", "day": 1, "hour": 5})
            self.assertEqual(len(admin_db.rows(inst.db, "SELECT name FROM GameSetting WHERE name LIKE 'quest_turn%'")), 1)
            quests.set_place("game", hour=0)
            self.assertEqual(admin_db.rows(inst.db, "SELECT name FROM GameSetting WHERE name LIKE 'quest_turn%'"), [])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class MailsTest(unittest.TestCase):
    def test_who_a_mail_is_for(self):
        with Server() as inst:
            sent = {who: mails.send({"line": {"en": who}, "who": who, "players": [2, 4, 4]}) for who in ("all", "new", "some")}
            self.assertEqual({who: m["to"] for who, m in sent.items()}, {"all": 5, "new": 0, "some": 2})
            member_rows(inst.db, [(6, "P6", "phone-6")])
            self.assertEqual({m["line"]["en"]: m["to"] for m in mails.listed()["items"]}, {"all": 6, "new": 1, "some": 2})
            self.assertEqual([m["line"]["en"] for m in mails.player_mails(6)["items"]], ["new", "all"])
            # Seven days unless said otherwise.
            self.assertEqual(sent["all"]["until"] - sent["all"]["from"], 7 * 86400)

    def test_a_mail_taken_back_stays_in_the_list(self):
        with Server() as inst:
            there = mails.send({"line": {"en": "There"}, "text": {"en": "Words"}, "picture": admin_db.PNG})["id"]
            planned = mails.send({"line": {"en": "Planned"}, "from": int(time.time()) + 3600})["id"]
            inst.put("INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (?, ?, 5, 'game')", [(2, there)])

            def listed():
                return {m["id"]: m for m in mails.listed()["items"]}
            # What can still be opened goes in two steps: taken back first.
            for number in (there, planned):
                with self.assertRaises(Refused) as e:
                    mails.remove(number)
                self.assertEqual((e.exception.status, e.exception.code), (409, "mail_there"))
                mails.withdraw(number)
                mails.withdraw(number)
            found = listed()
            self.assertEqual([(found[n]["state"], bool(found[n]["taken_back"]), found[n]["opened"]) for n in (there, planned)], [("taken_back", True, 1), ("not_sent", True, 0)])
            self.assertEqual((found[there]["text"]["en"], found[there]["picture"]["width"], [p["id"] for p in mails.opened(there)]), ("Words", 1, [2]))
            # Who opened it keeps it, and nobody else has it.
            self.assertEqual([[m["id"] for m in mails.player_mails(guid)["items"]] for guid in (2, 3)], [[there], []])
            mails.remove(there)
            mails.remove(planned)
            self.assertEqual(listed(), {})
            self.assertEqual([admin_db.rows(inst.db, f"SELECT COUNT(*) FROM {table}")[0][0] for table in ("Mail", "MailPicture", "PlayerMail")], [0, 0, 0])
            self.assertEqual([what for what, _, _ in noted()], ["mails:send", "mails:send", "mails:withdraw", "mails:withdraw", "mails:remove", "mails:remove"])

    def test_a_mail_with_a_time_to_come_is_changed(self):
        with Server() as inst:
            at = int(time.time()) + 3600
            first = mails.send({"line": {"en": "Soon", "ko": "곧"}, "text": {"en": "Words"}, "gift": {"type": "q", "value": 5}, "picture": admin_db.PNG, "who": "new", "days": 3, "from": at})
            member_rows(inst.db, [(6, "P6", "phone-6")])
            # What is left out stays: its picture, its days, and for whom it was first.
            new = mails.change(first["id"], {"line": {"en": "Sooner"}, "from": at - 1800})
            self.assertEqual((new["words"], new["gift"]["value"], new["who"], new["to"], new["until"] - new["from"], new["from"], new["picture"], new["state"]),
                             ({"line": {"en": "Sooner"}, "text": {"en": "Words"}}, 5, "new", 1, 3 * 86400, at - 1800, first["picture"], "later"))
            self.assertNotEqual(new["version"], first["version"])
            again = mails.change(first["id"], {"gift": None, "picture": None, "days": None, "who": "some", "players": [2]})
            self.assertEqual((again["gift"], again["picture"], again["until"], [p["id"] for p in again["players"]]), (None, None, None, [2]))
            # Another picture of the same size is another version, too.
            marks = []
            for colour in ((1, 2, 3), (250, 2, 3)):
                from PIL import Image
                drawn = io.BytesIO()
                Image.new("RGB", (9, 9), colour).save(drawn, "PNG")
                one = mails.change(first["id"], {"picture": drawn.getvalue()})
                marks.append((one["picture"]["digest"], one["version"]))
            self.assertEqual([len(set(of)) for of in zip(*marks)], [2, 2])
            # What cannot be kept changes nothing, the picture sent with it neither.
            before = mails.listed()["items"][0]
            for sent, code in (({"line": {"en": ""}}, "bad_line"), ({"days": 366}, "bad_days"), ({"from": "2026-01-01"}, "bad_from"), ({"players": [77], "picture": admin_db.PNG}, "player_not_found")):
                with self.assertRaises(Refused) as e:
                    mails.change(first["id"], sent)
                self.assertEqual(e.exception.code, code)
            self.assertEqual(mails.listed()["items"][0], before)
            self.assertEqual(mails.change(first["id"], {"from": None})["state"], "on")
            with self.assertRaises(Refused) as e:
                mails.change(first["id"], {"notice": True})
            self.assertEqual((e.exception.status, e.exception.code, e.exception.sentence()), (409, "mail_sent", "This mail is out already."))
            mails.withdraw(first["id"])
            with self.assertRaises(Refused) as e:
                mails.change(first["id"], {"notice": True})
            self.assertEqual((e.exception.status, e.exception.code), (409, "mail_taken_back"))

    def test_a_change_as_the_mail_goes_out(self):
        with Server() as inst:
            class Clock:
                """A clock that can be moved while a change is at work."""
                at = int(time.time())

                def time(self):
                    return self.at

            clock = Clock()
            mail = mails.send({"line": {"en": "Old"}, "picture": admin_db.PNG, "from": clock.at + 60})
            kept = admin_db.rows(inst.db, "SELECT m.words, p.digest FROM Mail AS m, MailPicture AS p")

            def slow(*args, work=mails.columns):
                # Its time comes between the first look at it and the end of the change.
                clock.at = mail["from"]
                return work(*args)
            with mock.patch.object(mails, "time", clock), mock.patch.object(mails, "columns", slow):
                with self.assertRaises(Refused) as e:
                    mails.change(mail["id"], {"line": {"en": "New"}, "picture": None})
                self.assertEqual(e.exception.code, "mail_sent")
                # Sent as it was, whole: its words and its picture.
                self.assertEqual(admin_db.rows(inst.db, "SELECT m.words, p.digest FROM Mail AS m, MailPicture AS p"), kept)
                # Not to be sent, asked in the last second: somebody may have opened it by then, so it was taken back.
                clock.at = mail["from"] - 0.5
                mails.withdraw(mail["id"])
            self.assertEqual(mails.listed()["items"][0]["state"], "taken_back")

    def test_the_letters_of_a_mail(self):
        with Server():
            # Line ends as the game draws them, no letter that splits the two languages in an answer, blanks at a line's end away.
            mail = mails.send({"line": {"en": "Hi\x1f there "}, "text": {"en": "one  \r\ntwo\x00\r\n"}})
            self.assertEqual((mail["line"]["en"], mail["text"]["en"]), ("Hi there", "one\ntwo"))
            for sent, code in (({"line": {"en": "x" * 41}}, "bad_line"), ({"line": {"en": "a\nb"}}, "bad_line"), ({"line": {"en": "a"}, "text": {"en": "\n".join("abcdefghijklm")}}, "bad_text"),
                               ({"line": {"en": "a"}, "gift": {"type": "max", "value": 0}}, "bad_gift_max"), ({"line": {"en": "a"}, "gift": {"type": "song", "value": 99}}, "bad_gift_gone")):
                with self.assertRaises(Refused) as e:
                    mails.send(sent)
                self.assertEqual(e.exception.code, code)

    def test_the_picture_of_a_mail(self):
        from PIL import Image

        def file(kind, size, mode="RGB", colour=(200, 40, 40), **more):
            out = io.BytesIO()
            Image.new(mode, size, colour).save(out, kind, **more)
            return out.getvalue()

        turned = Image.Exif()
        # A photo held upright, as a phone writes it: the sensor's own way up, with the turn and where it was taken beside it.
        turned[0x0112], turned[0x010E] = 6, "at home"
        with Server() as inst:
            for sent, size in ((file("PNG", (640, 360)), (640, 360)), (file("PNG", (40, 30), "RGBA", (200, 40, 40, 128)), (40, 30)), (file("JPEG", (4000, 3000), exif=turned), (960, 1280)), (file("GIF", (90, 60), "P", 7), (90, 60)),
                               (file("WEBP", (2560, 100)), (1280, 50)), (base64.b64encode(file("PNG", (12, 12))).decode(), (12, 12))):
                mail = mails.send({"line": {"en": "Look"}, "picture": sent})
                self.assertEqual((mail["picture"]["width"], mail["picture"]["height"]), size)
                kind, kept = mails.picture(mail["id"])
                with Image.open(io.BytesIO(kept)) as im:
                    self.assertEqual((kind, im.format, im.size, dict(im.getexif())), ("image/webp", "WEBP", size, {}))
                self.assertNotIn(b"at home", kept)
                # What its address has beside the number, which can be another mail's after a restore.
                self.assertEqual(mail["picture"]["digest"], hashlib.sha256(kept).hexdigest()[:16])
            self.assertEqual(len({m["picture"]["digest"] for m in mails.listed()["items"]}), 6)
            # See-through stays see-through, and one full of small things is light all the same.
            with Image.open(io.BytesIO(mails.picture(2)[1])) as im:
                self.assertEqual(im.mode, "RGBA")
            noise = io.BytesIO()
            Image.frombytes("RGB", (1280, 1280), random.Random(5).randbytes(1280 * 1280 * 3)).save(noise, "PNG")
            self.assertLess(len(mails.picture(mails.send({"line": {"en": "Noise"}, "picture": noise.getvalue()})["id"])[1]), 1024 * 1024)
            # No picture, one cut short, one past the limits by its bytes and by its size alone, and text that is no base64.
            before = len(mails.listed()["items"])
            with mock.patch.object(mails, "PICTURE_PIXELS", 99 * 99):
                for sent in (b"GIF89a", file("PNG", (64, 64))[:60], b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\x00" * (mails.PICTURE_MOST + 1), file("PNG", (100, 100)), "!!", "aGk=", 7):
                    with self.assertRaises(Refused) as e:
                        mails.send({"line": {"en": "Look"}, "picture": sent})
                    self.assertEqual(e.exception.code, "bad_picture")
            # A mail whose picture is refused is not sent without it; none is none.
            self.assertEqual(len(mails.listed()["items"]), before)
            plain = mails.send({"line": {"en": "Plain"}, "picture": None})
            self.assertIsNone(plain["picture"])
            with self.assertRaises(Refused) as e:
                mails.picture(plain["id"])
            self.assertEqual(e.exception.code, "no_picture")
            self.assertEqual([bool(m["picture"]) for m in mails.player_mails(2)["items"]], [False] + [True] * 7)
            self.assertEqual(len(admin_db.rows(inst.db, "SELECT mail_id FROM MailPicture")), 7)

    def test_the_welcome_mail_on_and_off(self):
        with Server() as inst:
            mails.switch_set("welcome", True)
            mails.switch_set("welcome", True)
            self.assertEqual([(m["set"], m["who"], m["until"], m["state"]) for m in mails.listed()["items"]], [("welcome", "new", None, "on")])
            mails.switch_set("welcome", False)
            self.assertEqual([m["state"] for m in mails.listed()["items"]], ["taken_back"])
            self.assertEqual([what for what, _, _ in noted()], ["mails:set-on", "mails:set-off"])


if __name__ == "__main__":
    unittest.main()
