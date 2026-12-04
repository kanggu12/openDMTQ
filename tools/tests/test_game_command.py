"""The game's locks, quests and mails from a terminal (cli/opendmtq_cli/game.py, admin/command.py): every command of both command lines
as it is typed, on a server's own database, with what it says and what it keeps.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there)."""

import argparse
import base64
import contextlib
import io
import json
import os
import random
import sys
import unittest
from unittest import mock

from tests import admin_db
from tests.test_admin import HAVE_FLASK

# The command line's modules, beside the tools in the repository (the tools container has them mounted so).
CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "cli")
if CLI not in sys.path:
    sys.path.append(CLI)
from opendmtq_cli import db, game, look  # noqa: E402  (after the path above)

if HAVE_FLASK:
    from opendmtq_tools.admin import goals
    from tests.test_goals import Server


class Place(db.Place):
    """A host install whose server does not run, on the test server's files."""

    def __init__(self, inst):
        self.inst, self.out = inst, []

    def values(self):
        return {}

    def environ(self):
        return {"OPENDMTQ_DB": self.inst.db}

    def ok(self, msg):
        self.out.append("ok " + msg)

    def say(self, msg=""):
        self.out.append(msg)

    def rows(self, pairs):
        self.out += [f"{label}: {value}" for label, value in pairs]

    def die(self, msg):
        self.out.append("error " + msg)
        raise SystemExit(1)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class GameCommandTest(unittest.TestCase):
    def setUp(self):
        self.inst = self.enterContext(Server())
        # The command is a program of its own: no request around it.
        self.inst.context.pop()
        self.addCleanup(self.inst.context.push)
        self.place = Place(self.inst)
        self.enterContext(mock.patch.dict(os.environ))

    def run_it(self, *argv):
        """A command as it is typed after ./opendmtq: (its exit status, what it said)."""
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        game.add_commands(sub, lambda name, args: game.dispatch(game.Game(self.place, db.InProcess()), name, args))
        self.place.out = []
        with contextlib.redirect_stderr(io.StringIO()) as wrong:
            try:
                args = parser.parse_args(["game", *argv])
                status = args.fn(args)
            except SystemExit as e:
                status = e.code
        return status, "\n".join(self.place.out) + wrong.getvalue()

    def said(self, *argv):
        status, out = self.run_it(*argv)
        self.assertEqual(status, 0, out)
        return out

    def test_a_server_with_nothing_of_it(self):
        self.assertEqual(self.said(), "Locked: nothing\nWeekly quest: none\nGame quest: none\nLevel quest: none\nMails: none")
        self.assertEqual(self.said("locks"), "Nothing is locked.")
        self.assertIn("No mail yet.", self.said("mails"))

    def test_what_there_is_by_number(self):
        found = self.said("songs", "made", "12")
        self.assertEqual(found, "  song:12  3 charts  Made 12\n    2 LINE  chart:120 EASY 3\n    3 LINE  chart:121 NORMAL 4\n    4 LINE  chart:122 HARD 5")
        # By its number as well, as it is written elsewhere too; all of them without their charts.
        self.assertEqual((self.said("songs", "song:12"), len(self.said("songs", "12").splitlines())), (found, 4))
        self.assertEqual(self.run_it("songs", "song:1234")[0], 1)
        listed = self.said("songs").splitlines()
        self.assertEqual((len(listed), "  song:2   3 charts  Made 2" in listed, "  song:30  3 charts  Made 30 (hidden)" in listed), (30, True, True))
        self.assertIn("(hidden)", self.said("songs", "Made 30"))
        self.assertIn("item:90001  Note", self.said("items"))
        self.assertIn("Ten", self.said("achievements"))
        self.assertEqual(self.run_it("songs", "nothing like it"), (1, "error no song is named like nothing like it"))

    def test_a_song_of_many_charts_in_a_terminal(self):
        charts = [{"pattern_id": 1000 + n, "line": 3 + n // 8, "signature": n % 4, "difficulty": 10} for n in range(16)]
        self.inst.write("custom/songList.json", json.dumps([{"song_id": 5, "name": "long", "full_name": "가나다라" * 6, "artist_name": "Ann", "genre": "Pop", "song_patterns": charts}]))
        found = self.said("songs", "5").splitlines()
        # From EASY to EXPERT, also where a chart was added after the others.
        self.assertEqual(found[1:3], ["    2 LINE  chart:1000 EASY 10  chart:1004 EASY 10  chart:1001 NORMAL 10", "            chart:1005 NORMAL 10  chart:1002 HARD 10  chart:1006 HARD 10"])
        self.assertLessEqual(max(map(look.columns, found)), 80)

    def test_locks(self):
        self.assertEqual(self.said("lock", "Made 1", "song:2,3", "--level", "20", "--look"), "Opens at level 20.\nOpen for 5 of 5 players now.")
        self.assertEqual(self.said("locks"), "Nothing is locked.")
        self.assertIn("ok 3 locks kept", self.said("lock", "Made 1", "song:2,3", "--level", "20"))
        self.assertIn("ok 2 locks kept", self.said("lock", "chart:120", "item:90001", "--record", "grade=S,line=4,difficulty=hard,count=2", "--date", "2036-12-24 18:00", "--every", "--played-too", "--until", "2037-01-01"))
        listed = self.said("locks")
        self.assertRegex(listed, r"chart:120 +Made 12 2 LINE EASY +open for 0 of 5 +Opens when all of these are done\..*\(until 2037-01-01 00:00\)")
        self.assertIn("Locked: 3 songs, 1 chart, 1 item", self.said())
        # What waits for a gift that nothing gives says so, as it is made and in the list.
        self.assertIn("Open for 0 of 5 players now. Nothing opens it yet.", self.said("lock", "song:9", "--given"))
        self.assertRegex(self.said("locks"), r"song:9 +Made 9 +open for 0 of 5, nothing opens it")
        self.said("unlock", "song:9")
        # A title that several songs have words of, a price on an item, nothing that opens it: said, nothing kept.
        status, out = self.run_it("lock", "Made", "--level", "3")
        self.assertEqual((status, out.startswith("error 30 songs are named like Made: ")), (1, True))
        self.assertEqual(self.run_it("lock", "item:90001", "--max", "5"), (1, "error This condition is for songs alone."))
        self.assertIn("say what opens it", self.run_it("lock", "song:1")[1])
        self.assertIn("a record is a best play", self.run_it("lock", "song:1", "--record", "combo=5")[1])
        self.assertIn("error Made 4 cannot be played while it is locked", self.run_it("lock", "song:4", "--record", "clear,song=4")[1])
        self.assertEqual(self.run_it("lock", "song:4", "--nobody", "--until", "2026-01-01"), (1, "error The end is already past."))
        self.assertIn("ok 1 lock taken off", self.said("unlock", "song:2"))
        self.assertIn("ok 4 locks taken off", self.said("unlock", "--all"))
        # As many songs at once as a server has.
        many = [{"song_id": n, "name": f"made{n}", "full_name": f"Made {n}", "artist_name": "Ann", "genre": "Pop", "song_patterns": []} for n in range(1, 1501)]
        with mock.patch.object(goals.song_pages, "served_song_list", lambda: many):
            self.assertIn("ok 1,500 locks kept", self.said("lock", *(f"song:{n}" for n in range(1, 1501)), "--nobody"))
            self.assertIn("ok 1,500 locks taken off", self.said("unlock", "--all"))
        self.assertIn("nothing of that was locked", self.said("unlock", "song:2"))
        # The log of changes says who: the command.
        self.assertEqual({(line["what"], line["who"]) for line in admin_db.changes(self.inst.db)}, {("locks:save", "./opendmtq"), ("locks:remove", "./opendmtq"), ("locks:remove-all", "./opendmtq")})

    def test_one_player(self):
        self.said("lock", "song:1,2", "--nobody")
        self.assertEqual(self.said("open", "3", "song:1"), "ok P3: 1 thing unlocked")
        self.said("close", "3", "Made 7")
        found = self.said("player", "3")
        self.assertRegex(found, r"song:1 +Made 1 +open, by hand")
        self.assertRegex(found, r"song:7 +Made 7 +locked, by hand")
        self.said("rule", "3", "song:1", "song:7")
        self.assertNotIn("by hand", self.said("player", "3"))
        self.assertEqual(self.run_it("player", "77"), (1, "error There is no player 77. Nothing was changed."))

    def test_prices(self):
        self.assertIn("300 MAX POINT", self.said("prices"))
        self.assertEqual(self.said("price", "120", "chart:121", "1,500"), "ok a play of 2 charts costs 1,500 MAX POINT")
        self.assertEqual(self.said("price", "chart:11", "0"), "ok a play of 1 chart costs nothing")
        self.assertRegex(self.said("prices"), r"chart:120 +Made 12 2 LINE EASY +1,500 MAX POINT +set here")
        self.assertEqual(self.said("price", "chart:11,120,121", "own"), "ok a play of 3 charts costs what the game's own table says")
        # A song or an item has no price of a play: said with what the song's charts are.
        for typed, words in (("song:3", "a price is a chart's, and song:3 is none: the song's are chart:30,31"), ("Made 3", "a price is a chart's, and song:3 is none"), ("item:90001", "a price is a chart's, and item:90001 is none")):
            self.assertIn(words, self.run_it("price", typed, "5")[1])

    def test_quests(self):
        self.assertIn("Today", self.said("quest", "on", "daily") + " Today")
        self.assertRegex(self.said("quests"), r"daily +game +.* on")
        made = self.said("quest", "add", "--place", "weekly", "--goal", "grade=A,count=3,different", "--goal", "all-combo", "--gift", "max=2,000", "--gift", "song=4", "--name", "Two things", "--name-ko", "두 가지")
        self.assertIn("Gives: 2,000 MAX POINT + Made 4", made)
        number = admin_db.rows(self.inst.db, "SELECT id FROM Quest WHERE place = 'weekly'")[0][0]
        self.assertRegex(self.said("quests"), rf"{number} +now +Two things")
        # What is not named stays, of its words as well.
        self.said("quest", "change", str(number), "--text", "For all", "--name", "Two of them")
        self.assertEqual(json.loads(admin_db.rows(self.inst.db, f"SELECT words FROM Quest WHERE id = {number}")[0][0]), {"name": {"en": "Two of them", "ko": "두 가지"}, "text": {"en": "For all"}})
        self.said("quest", "change", str(number), "--name", "Two things")
        self.said("quest", "change", str(number), "--no-gift", "--new")
        self.assertEqual(admin_db.rows(self.inst.db, f"SELECT gifts, who, since_guid FROM Quest WHERE id = {number}"), [("[]", "new", 5)])
        self.assertEqual(self.said("quest", "off", str(number)), "ok Two things is off")
        self.assertEqual(self.said("quest", "place", "weekly", "--each", "week", "--day", "friday", "--hour", "20"), "ok weekly: a new quest each Friday at 20:00")
        self.said("quest", "order", "weekly", str(number))
        self.assertEqual(self.said("quest", "done", str(number)), "Nobody has done it yet.")
        self.assertEqual(self.said("quest", "place", "weekly", "--off"), "ok weekly: off")
        self.assertEqual(admin_db.rows(self.inst.db, "SELECT is_on FROM Quest WHERE id = ?", (number,)), [(0,)])
        self.assertEqual(self.said("quest", "place", "weekly", "--on"), "ok weekly: a new quest each Friday at 20:00")
        self.assertEqual(admin_db.rows(self.inst.db, "SELECT is_on FROM Quest WHERE id = ?", (number,)), [(1,)])
        self.assertEqual(self.run_it("quest", "order", "game", "99"), (1, "error The place has no quest of these numbers: 99."))
        self.said("quest", "add", "--place", "weekly", "--goal", "clear")
        self.assertEqual(self.run_it("quest", "order", "weekly", str(number)), (1, f"error The order is of every quest of the place. Missing: {number + 1}."))
        self.assertEqual(self.run_it("quest", "change", str(number), "--level", "5"), (1, "error Only a quest of the place level has a level."))
        self.assertEqual(self.said("quest", "remove", str(number)), f"ok quest {number} is gone")
        self.assertEqual(self.run_it("quest", "on", "licences"), (1, "error New players start at level 99: no licence is above it."))
        self.assertEqual(self.run_it("quest", "on", "hourly"), (1, "error There is no such ready-made line."))
        self.assertIn("grade needs a value", self.run_it("quest", "add", "--goal", "grade")[1])
        self.assertIn("say what is to be done", self.run_it("quest", "add")[1])

    def test_mails(self):
        sent = self.said("mail", "send", "Thanks", "--text", "For playing.\\nSee you", "--gift", "q=50", "--player", "2", "--player", "4")
        self.assertIn("To: 2 players", sent)
        self.assertEqual(admin_db.rows(self.inst.db, "SELECT words, until_at - show_at FROM Mail"), [('{"line": {"en": "Thanks"}, "text": {"en": "For playing.\\nSee you"}}', 7 * 86400)])
        self.assertIn("To: everybody who comes from now on", self.said("mail", "send", "Hi", "--new", "--stays"))
        self.assertIn("To: everybody, 5 players now", self.said("mail", "send", "Hello"))
        # A mail has one gift; the last of two would have been it without a word.
        status, out = self.run_it("mail", "send", "Two gifts", "--gift", "max=100", "--gift", "q=5")
        self.assertEqual((status, "a mail has one gift: --gift is there twice" in out), (2, True), out)
        self.assertNotIn("Two gifts", self.said("mails"))
        # A picture from a file of this PC: its size said, what is none refused, a file that is not there named.
        picture = os.path.join(os.path.dirname(self.inst.db), "cup.png")
        with open(picture, "wb") as f:
            f.write(base64.b64decode(admin_db.PNG))
        self.assertIn("Picture: 1 x 1", self.said("mail", "send", "Look", "--picture", picture))
        self.assertEqual(self.run_it("mail", "send", "Look", "--picture", __file__), (1, "error This file cannot be read as a picture (PNG, JPEG, WebP or GIF)."))
        self.assertIn("cannot be read", self.run_it("mail", "send", "Look", "--picture", picture + ".none")[1])
        # A drawing as large as people's are.
        from PIL import Image
        Image.frombytes("RGB", (400, 300), random.Random(5).randbytes(400 * 300 * 3)).save(picture, "PNG")
        self.assertGreater(os.path.getsize(picture), 300000)
        self.assertIn("Picture: 400 x 300", self.said("mail", "send", "Large", "--picture", picture))
        self.assertRegex(self.said("mails"), r"1 +there +Thanks +50 Q POINT +opened by 0 of 2 +P2, P4 +until ")
        self.inst.put("INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (?, 1, 5, 'game')", [(2,)])
        self.assertIn("in the game", self.said("mail", "opened", "1"))
        self.assertIn("error Thanks is still there", self.run_it("mail", "remove", "1")[1])
        self.assertEqual(self.said("mail", "back", "1"), "ok Thanks is taken back; 1 player keeps what they opened")
        # Asked again, it does not go from the list without being told to.
        self.assertEqual(self.run_it("mail", "back", "1"), (1, "error Thanks is taken back already (./opendmtq game mail remove 1 takes it from the list)"))
        # One with a time to come: what is not named stays, and it can be held back.
        self.assertIn("ok goes out 2036-12-24 18:00", self.said("mail", "send", "Soon", "--line-ko", "곧", "--text", "Words", "--gift", "q=5", "--picture", picture, "--days", "3", "--from", "2036-12-24 18:00"))
        soon = admin_db.rows(self.inst.db, "SELECT MAX(id) FROM Mail")[0][0]
        changed = self.said("mail", "change", str(soon), "--line", "Sooner", "--from", "2036-12-20 18:00", "--no-picture", "--player", "2")
        self.assertIn(f"Mail: {soon}, Sooner\nGives: 5 Q POINT\nTo: 1 player\nFrom: 2036-12-20 18:00\nUntil: 2036-12-23 18:00\nok goes out 2036-12-20 18:00", changed)
        self.assertEqual(json.loads(admin_db.rows(self.inst.db, f"SELECT words FROM Mail WHERE id = {soon}")[0][0]), {"line": {"en": "Sooner", "ko": "곧"}, "text": {"en": "Words"}})
        self.assertEqual(self.run_it("mail", "change", "2", "--line", "Late"), (1, "error This mail is out already."))
        self.assertIn("there is no mail 99", self.run_it("mail", "change", "99", "--line", "None")[1])
        self.assertEqual(self.said("mail", "back", str(soon)), "ok Sooner is not sent")
        self.assertRegex(self.said("mails"), rf"{soon} +not sent +Sooner")
        self.assertEqual(self.said("mail", "remove", str(soon)), "ok Sooner is gone from the list")
        self.assertNotIn("Sooner", self.said("mails"))
        self.assertEqual(self.said("mail", "on", "welcome"), "ok welcome is on")
        self.assertIn("Welcome", self.said("mails"))
        self.said("mail", "off", "welcome")
        # To players who were deleted since, and what else is theirs alone.
        self.said("quest", "add", "--goal", "clear", "--player", "4")
        self.inst.put("DELETE FROM Member WHERE id = ?", [(4,)])
        self.said("mail", "send", "Alone", "--player", "3")
        self.inst.put("DELETE FROM Member WHERE id = ?", [(3,)])
        listed = self.said("mails")
        self.assertRegex(listed, r"there, its player was deleted +Alone +no gift +Player 3 \(deleted\)")
        self.assertRegex(listed, r"taken back +Thanks .*P2, Player 4 \(deleted\)")
        self.assertRegex(self.said("quests"), r"on, its player was deleted +Clear one song")

    def test_a_database_that_is_not_ready(self):
        os.remove(self.inst.db)
        self.assertEqual(self.run_it("locks"), (1, "error the server has no database yet: start it once first"))
        admin_db.make(self.inst.db)
        self.inst.put("UPDATE OdqSchema SET version = ?", [(2,)])
        self.assertEqual(self.run_it("locks"), (1, "error the database is not prepared for this release yet: ./opendmtq db migrate does it"))


if __name__ == "__main__":
    unittest.main()
