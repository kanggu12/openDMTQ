"""Tests for the Game page, the Songs page's locks and a player's page (tools/opendmtq_tools/admin/game_page.py): that they open in both
languages with nothing and with much to show, that a form gives back what it was filled with, what each button makes, and at which
field a refusal stands. What is behind them has its own tests (test_goals.py).

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there)."""

import base64
import hashlib
import html
import io
import json
import os
import re
import sqlite3
import time
import unittest
from unittest import mock

from tests import admin_db
from tests.test_admin import HAVE_FLASK

if HAVE_FLASK:
    from opendmtq_tools import admin, conditions
    from opendmtq_tools.admin import game_page, goals, locks, mails, quests
    from tests.test_goals import SONGS, Server

DAY = 86400
BASE = "/opendmtq/admin"
# Every kind of condition a lock's sheet offers, as it is kept; a record and plays on any song, on the locked one and on another.
RULES = [{"type": "nobody"}, {"type": "level", "value": 20}, {"type": "max", "value": 5000}, {"type": "q", "value": 20}, {"type": "date", "value": 1893456000},
         {"type": "given"}, {"type": "achievement", "value": 1}, {"type": "plays", "value": 50}, {"type": "plays", "value": 5, "song": 3}, {"type": "plays", "value": 5, "song": 4},
         {"type": "record", "what": "grade", "value": "S", "count": 3}, {"type": "record", "what": "clear", "song": 3}, {"type": "record", "what": "accuracy", "value": 95, "song": 4},
         {"type": "record", "what": "score", "value": 500000, "count": 2, "line": 4, "signature": 1, "stars": 3}, {"type": "record", "what": "all_combo", "count": 1}]


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class Pages(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.server.__enter__()
        self.addCleanup(self.server.__exit__)
        # The Songs page lists what was imported; and players start at level 1, so that a lock of a level holds.
        os.makedirs(self.server.path("none"))
        self.server.write("none/songs.json", json.dumps(SONGS))
        admin.game.save_settings(start_level=1)
        self.server.put("UPDATE PlayerState SET exp = ?", [(0,)])
        self.server.sign_in()
        self.csrf = re.search(r'name="csrf" value="([^"]*)"', self.page("/game")).group(1)

    def page(self, path, lang="en", code=200):
        self.server.client.set_cookie("opendmtq_lang", lang)
        answer = self.server.client.get(BASE + path)
        self.assertEqual(answer.status_code, code, path)
        return answer.get_data(as_text=True)

    @staticmethod
    def filled(values):
        """A form's values as a browser sends them: texts."""
        return game_page.Form({name: [str(one) for one in value] if isinstance(value, list) else str(value) if isinstance(value, int) else value for name, value in values.items()})

    def send(self, path, quiet=False, **fields):
        """A form sent from a page: the page that comes back. quiet: by the page's script, which puts what is refused at its field."""
        data = {"csrf": self.csrf, **fields}
        answer = self.server.client.post(BASE + path, data=data, headers={"X-Requested-With": "fetch"} if quiet else {}, follow_redirects=True, content_type="multipart/form-data")
        self.assertEqual(answer.status_code, 200, path)
        return answer.get_data(as_text=True)

    def wrong(self, page):
        """What a page's script is told of a refused form: (the form, the field, the words), None for nothing."""
        found = re.search(r'<div id="form-wrong"[^>]*data-form="([^"]*)" data-field="([^"]*)" data-words="([^"]*)"', page)
        return found and tuple(html.unescape(part) for part in found.groups())

    def now(self):
        """What the pages are worked out from, read anew."""
        with admin.core.db() as con:
            return game_page.Now(con)

    def values(self, number):
        """A quest as its form is filled in with it."""
        with admin.core.db() as con:
            k = game_page.Now(con)
            return game_page.quest_values(k, k.known.quests[number])

    def seen(self, page, *names):
        """What the page has of these things, as its script sends it with a change of them."""
        had = json.loads(html.unescape(re.search(r'id="seen"[^>]*data-of="([^"]*)"', page).group(1)))
        return [f"{name} {had.get(name, '')}" for name in names]

    def quest(self, number):
        return next(q for place in quests.listed()["places"] for q in place["quests"] if q["id"] == number)

    def place(self, name):
        return next(place for place in quests.listed()["places"] if place["place"] == name)

    # ------------------------------------------------------------------------------------------------ the pages themselves

    def assert_worded(self, page, where):
        """No text's name in its place, and no value that never came."""
        seen = re.sub(r"<script[\s\S]*?</script>|<[^>]+>", " ", page)
        self.assertEqual(re.findall(r"\b(?:goals|songs|game|set|drop)\.[a-z_]{3,}\b", seen), [], where)
        # (None is also a word of the pages: no gift, no mail.)
        self.assertNotRegex(re.sub(r">?\s*None(?: sent yet)?\s*<", "", re.sub(r"<script[\s\S]*?</script>", "", page)), r">[^<]*\bNone\b[^<]*<", where)
        self.assertNotRegex(seen, r"\{[a-z]+\}|Undefined", where)

    def test_the_pages_with_nothing_and_with_everything(self):
        for lang in ("en", "ko"):
            for path in ("/game", "/songs", "/players/1"):
                self.assert_worded(self.page(path, lang), (lang, path, "nothing"))
        self.fill()
        for lang in ("en", "ko"):
            for path in ("/game", "/songs", "/players/1"):
                self.assert_worded(self.page(path, lang), (lang, path, "everything"))
        # The lists of who, read as they are opened.
        for path in ("/game/mails/1/people", "/game/quests/1/people"):
            self.assert_worded(self.page(path), path)

    def test_the_numbers_that_come_after_the_page(self):
        # On a server with so many plays that it takes seconds for how many players a lock is open, the pages stand without those numbers and ask
        # for them: what they get is what they would have had.
        self.fill()
        rule = {"type": "record", "what": "clear", "count": 3}
        locks.save([{"kind": "song", "id": 25}, {"kind": "song", "id": 26}], {"rules": [rule], "mode": "any"})

        def rows(page):
            """What each song's key and each lock's line say of it: {its place's name: the words}."""
            found = dict(re.findall(r'id="(song-\d+)"[\s\S]*?class="song-state[\s\S]*?<b>[\s\S]*?</b>\s*<span[^>]*>(?:<span[^>]*>)?([^<]*)<', page))
            return found | dict(re.findall(r'id="(lock-\d+)"[\s\S]*?<span class="mail-when[^>]*>([^<]*)</span>', page))

        for lang in ("en", "ko"):
            whole = {path: self.page(path, lang) for path in ("/songs", "/game")}
            self.assertNotIn("data-coming=", "".join(whole.values()))
            with mock.patch.object(goals, "AT_ONCE", -1), mock.patch.dict(goals._KEPT, clear=True):
                for path, of in (("/songs", "?of=songs"), ("/game", "")):
                    late = self.page(path, lang)
                    self.assert_worded(late, (lang, path))
                    self.assertIn(f'data-coming-from="{BASE}/game/locks/open{of}"', late)
                    coming = set(re.findall(r'data-coming="([^"]*)"', late))
                    self.assertGreater(len(coming), 5, path)
                    came = json.loads(self.page(f"/game/locks/open{of}", lang))
                    self.assertEqual(coming - set(came), set())
                    had = rows(whole[path])
                    for name in coming:
                        self.assertIn(f">{html.escape(came[name][0])}<", whole[path], (lang, path, name))
                        if name in had:
                            self.assertEqual(html.escape(came[name][0]), had[name], (lang, path, name))
        # A lock that nobody asked yet, in its sheet: the number in a second answer.
        form = {"csrf": self.csrf, "target": ["song:3", "song:4"], "rule": "record", "record_what": "clear", "record_on": "any", "record_count": "2"}
        with mock.patch.object(goals, "AT_ONCE", -1):
            late, whole = (self.server.client.post(f"{BASE}/game/locks/look{more}", data=form).get_data(as_text=True) for more in ("", "?wait"))
        self.assertIn('data-coming="look"', late)
        self.assertNotIn("data-coming", whole)
        self.assertRegex(whole, r'class="share-words">[^<]+<')

    def fill(self):
        """Quests in every place, mails of every kind, a lock of every kind, and what players did of them."""
        for key in conditions.book()["sets"]:
            quests.switch_set(key, True)
        quests.save(None, {"place": "weekly", "words": {"name": {"ko": "이름"}, "text": {"en": "Text"}}, "goals": [{"what": "clear", "count": 3}, {"what": "grade", "value": "S", "song": 2}],
                           "gifts": [{"type": "song", "value": 5}, {"type": "max", "value": 10}], "who": "some", "players": [1], "from": 1893456000})
        mails.switch_set("welcome", True)
        mails.send({"line": {"en": "To all"}, "text": {"en": "Hello {server}"}, "gift": {"type": "q", "value": 5}, "picture": admin_db.PNG})
        mails.send({"line": {"en": "Later"}, "who": "some", "players": [1, 2], "from": int(time.time()) + DAY})
        for n, rule in enumerate(RULES):
            locks.save([{"kind": "song", "id": n + 1}], {"rules": [rule], "mode": "any"})
        locks.save([{"kind": "chart", "id": 160}, {"kind": "item", "id": 30001}], {"rules": [{"type": "level", "value": 99}, {"type": "given"}], "mode": "any", "until": 1893456000})
        self.server.put("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, changed_at, changed_by) VALUES (?, ?, 'any', ?, 0, 1, '')",
                        [("song", 99, '[{"type": "level", "value": 2}]'), ("song", 20, '[{"type": "quest", "value": 999}]')])
        locks.settle(1, [{"kind": "song", "id": 1}], "open")
        locks.settle(1, [{"kind": "song", "id": 21}], "closed")

    def test_a_page_needs_a_sign_in_and_a_form_its_token(self):
        bare = admin.app.test_client()
        for path in ("/game", "/game/mails/1/picture", "/game/quests/1/people"):
            self.assertEqual(bare.get(BASE + path).status_code, 302, path)
        for path in ("/game/quests", "/game/mails", "/game/locks", "/game/prices", "/game/welcome", "/game/places/game", "/game/sets/daily", "/players/1/locks"):
            self.assertEqual(self.server.client.post(BASE + path, data={"on": "on", "line_en": "Hi", "target": "song:1"}).status_code, 302, path)
        self.assertEqual((self.place("game")["quests"], mails.listed()["items"], locks.listed()["items"]), ([], [], []))

    # ------------------------------------------------------------------------------------------------ quests

    def test_a_places_switch_puts_its_first_line_there_and_keeps_what_was_on(self):
        page = self.send("/game/places/game", on="on")
        self.assertIn("Three songs a day", page)
        there = self.place("game")["quests"]
        self.assertTrue(there and all(q["on"] for q in there))
        # Beside the owner's own and with one of them off: off and on again is the same.
        own = quests.save(None, {"place": "game", "goals": [{"what": "clear"}]})["id"]
        aside = quests.save(None, {"place": "game", "goals": [{"what": "clear", "count": 9}], "on": False})["id"]
        on = lambda: [q["id"] for q in self.place("game")["quests"] if q["on"]]
        before = on()
        self.assertTrue(own in before and aside not in before)
        self.send("/game/places/game", on="off")
        self.assertEqual(on(), [])
        self.send("/game/places/game", on="on")
        self.assertEqual(on(), before)

    def test_when_a_places_next_quest_comes(self):
        self.send("/game/places/weekly", on="on")
        self.send("/game/places/weekly", each="week", day="3", hour="18:00")
        place = self.place("weekly")
        self.assertEqual((place["each"], place["day"], place["hour"]), ("week", 3, 18))
        self.assertIn("Every Wednesday, 18:00", self.page("/game"))

    def test_a_quests_form_gives_back_what_it_was_filled_with(self):
        self.fill()
        # With what only the API makes: a chart given, stars asked, days of its own.
        self.server.put("UPDATE Quest SET goals = ?, gifts = ?, from_at = ?, until_at = ? WHERE id = ?",
                        [(json.dumps([{"what": "score", "value": 600000, "line": 4, "signature": 1, "stars": 3, "count": 2, "different": 1}, {"what": "play", "song": 2}]),
                          json.dumps([{"type": "chart", "value": 21}, {"type": "exp", "value": 50}]), 1893423600, 1893596400, 1)])
        k = self.now()
        for q in k.quests:
            form = self.filled(self.values(q["id"]))
            again = game_page.quest_form(form, k)
            for part in ("goals", "who", "players"):
                self.assertEqual(again[part], q[part], (q["id"], part))
            # (What is in the game's list first, a song before an amount, is the form's own order.)
            self.assertCountEqual(again["gifts"], q["gifts"], q["id"])
            for part in ("name", "text"):
                self.assertEqual({code: words for code, words in again["words"][part].items() if words}, q["words"].get(part, {}), (q["id"], part))
            if q["from_at"] or q["until_at"]:
                form["turn"] = "days"
                days = game_page.quest_form(form, k)
                self.assertEqual([time.strftime("%Y-%m-%d", time.localtime(days[at])) if days[at] else None for at in ("from_at",)],
                                 [time.strftime("%Y-%m-%d", time.localtime(q["from_at"])) if q["from_at"] else None])
        # Sent back as it was, the owner's own is the same quest.
        own = k.known.quests[max(q["id"] for q in k.quests if not q["set"])]
        before = self.quest(own["id"])
        self.send("/game/quests", **{name: value for name, value in self.values(own["id"]).items() if name != "own"})
        self.assertEqual(self.quest(own["id"]), before)

    def test_a_quest_made_and_put_after_the_one_that_is_on(self):
        self.send("/game/places/weekly", on="on")
        page = self.send("/game/quests", place="weekly", what_0="clear", count_0="10", line_0="3", what_1="grade", grade_1="A", count_1="3", gift=["max", "song"], gift_max="3,000", gift_song="5",
                         who="all", turn="next", name_en="Mine", name_ko="", text_en="", text_ko="")
        self.assertIn("Mine", page)
        line = self.place("weekly")["quests"]
        now = self.place("weekly")["now"]
        after = [q["id"] for q in line][[q["id"] for q in line].index(now) + 1]
        made = self.quest(after)
        self.assertEqual((made["name"]["ko"], made["set"], made["on"]), ("Mine", None, True))
        self.assertEqual([(g["what"], g.get("value"), g.get("count"), g.get("line")) for g in made["goals"]], [("clear", None, 10, 3), ("grade", "A", 3, None)])
        # What stands on the game's row is the song.
        self.assertEqual([(g["type"], g["value"]) for g in made["gifts"]], [("song", 5), ("max", 3000)])
        self.send("/game/quests", quest=str(after), action="off")
        self.assertFalse(self.quest(after)["on"])
        self.send("/game/quests", quest=str(after), action="delete")
        self.assertNotIn(after, [q["id"] for q in self.place("weekly")["quests"]])

    def test_the_days_of_a_quest_are_whole_days(self):
        self.send("/game/quests", place="weekly", what_0="clear", who="all", turn="days", **{"from": "2030-12-10", "until": "2030-12-12"})
        made = self.place("weekly")["quests"][0]
        self.assertEqual([time.strftime("%Y-%m-%d %H:%M", time.localtime(made[at])) for at in ("from", "until")], ["2030-12-10 00:00", "2030-12-13 00:00"])
        values = self.values(made["id"])
        self.assertEqual((values["from"], values["until"]), ("2030-12-10", "2030-12-12"))

    def test_what_a_quest_is_refused_for_stands_at_its_field(self):
        locks.save([{"kind": "song", "id": 5}], {"rules": [{"type": "given"}], "mode": "any"})
        good = {"place": "weekly", "what_0": "clear", "count_0": "3", "who": "all", "gift": "max", "gift_max": "10", "tongue": "en"}
        for field, words, changed in [
                ("count_1", "kind to play here: ", {"what_1": "clear", "count_1": "900", "different_1": "1"}),
                ("song_0", "There is no song 30 to play", {"song_0": "30"}),
                ("song_1", "only this quest opens that song", {"what_1": "clear", "song_1": "5", "gift": "song", "gift_song": "5"}),
                ("gift_song", "nothing of that number", {"gift": "song", "gift_song": "77"}),
                ("find", "Pick 1 to", {"who": "some"}),
                ("until", "The end is before the beginning", {"turn": "days", "from": "2030-12-10", "until": "2030-12-01"}),
                ("until", "already past", {"turn": "days", "from": "2020-12-01", "until": "2020-12-10"}),
                ("text_en", "letters fit", {"text_en": "x" * 2000}),
                ("level", "A level is from", {"place": "level", "level": "0"})]:
            with self.subTest(field):
                found = self.wrong(self.send("/game/quests", quiet=True, **{**good, **changed}))
                # (A level below the first is put to it while the form is read: nothing to say.)
                if field == "level":
                    self.assertIsNone(found)
                    continue
                self.assertEqual((found[0], found[1]), ("quest-form", field))
                self.assertIn(words, found[2])
        self.assertEqual(self.place("weekly")["quests"], [])
        # Without the page's script the same words are the page's message.
        self.assertIn("only this quest opens that song", html.unescape(self.send("/game/quests", **{**good, "song_0": "5", "gift": "song", "gift_song": "5"})))

    def test_a_quest_as_it_is_typed(self):
        look = self.send("/game/quests/look", place="weekly", what_0="clear", count_0="3", what_1="combo", combo_1="", gift="max", gift_max="3000", tongue="ko", name_en="Only English")
        self.assertIn('lang="ko"', look)
        self.assertIn("3곡 클리어", look)
        self.assertIn("Only English", look)
        # An empty number has what the form starts with, and says nothing yet.
        self.assertNotIn("data-look-wrong", look)
        look = self.send("/game/quests/look", place="weekly", what_0="clear", song_0="30")
        self.assertEqual(json.loads(html.unescape(re.search(r'data-look-wrong="([^"]*)"', look).group(1)))["field"], "song_0")
        # With many goals the game's page of it has no room for the text.
        many = {f"what_{i}": "clear" for i in range(5)}
        self.assertRegex(self.send("/game/quests/look", place="weekly", text_en="Words", **many), r'data-room="[^"]+5 goals')

    def test_a_gifts_number_on_the_pages_and_on_the_games_screen(self):
        self.send("/game/quests", place="weekly", what_0="clear", count_0="1", gift="max", gift_max="3000", name_en="The winter line", turn="next")
        page = self.page("/game")
        # The place and its row in the line as the pages write numbers; the game's own screen as the game draws it, without a comma.
        self.assertIn('<span class="gq-gift">3,000 MAX</span>', page)
        self.assertIn('<span class="gq-gift">3000 MAX</span>', page[page.index('id="quests-sheet"'):])
        self.assertIn('<span class="gq-gift">3000 MAX</span>', self.send("/game/quests/look", place="weekly", what_0="clear", gift="max", gift_max="3000"))
        self.assertIn('<span class="gq-gift">3,000 MAX</span>', self.page("/players/1"))

    def test_who_is_how_far_with_a_quest(self):
        self.send("/game/places/weekly", on="on")
        place = self.place("weekly")
        number, around = place["now"], self.now().lines["weekly"]["round"]["id"]
        goals_of = self.now().known.quests[number]["goals"]
        key = game_page.quest_rules.goal_key(goals_of[0])
        need = goals_of[0]["count"]
        self.server.put("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (?, ?, ?, ?, ?, 1)",
                        [(1, number, around, json.dumps({key: 1}), None), (2, number, around, json.dumps({key: need - 1}), None), (3, number, around, "{}", int(time.time()))])
        page = self.page(f"/game/quests/{number}/people")
        # Done, then the nearest first; nobody who has not begun.
        self.assertEqual(re.findall(r"<b>(P\d)</b>", page), ["P3", "P2", "P1"])
        self.assertIn(f"{need - 1} / {need}" if len(goals_of) == 1 else f"{int(100 * (need - 1) / need / len(goals_of))}%", page)
        self.assertEqual(self.page("/game/quests/999/people").strip(), "")

    def test_a_quest_moved_along_its_line(self):
        for n in (1, 2, 3):
            self.send("/game/quests", place="weekly", what_0="clear", count_0=str(n), name_en=f"Number {n}", turn="last")
        self.send("/game/places/weekly", on="on")
        shown = lambda: [q["id"] for q in game_page.shown_line(self.now(), "weekly")]
        first, second, third = shown()
        self.assertIn("The order is saved", self.send("/game/places/weekly/order", move=f"{third}:-1"))
        self.assertEqual(shown(), [first, third, second])
        # The one that is on stays before the others; past an end there is nothing to move.
        for move in (f"{third}:-1", f"{first}:1", f"{second}:1"):
            self.send("/game/places/weekly/order", move=move)
        self.assertEqual(shown(), [first, third, second])
        self.assertIn("There is no such quest", self.send("/game/places/weekly/order", move="999:1"))

    def test_what_only_a_quest_opens_goes_with_it_where_it_is_asked_for(self):
        by = lambda *numbers: [{"type": "quest", "value": number} for number in numbers]
        for how, send, free, kept in [
                ("deleted", lambda n, **more: self.send("/game/quests", quest=str(n), action="delete", **more), "yes", [8]),
                ("deleted, left", lambda n, **more: self.send("/game/quests", quest=str(n), action="delete", **more), "", [5, 6, 7, 8]),
                ("taken out", lambda n, **more: self.send("/game/quests", quest=str(n), action="off", **more), "yes", [8]),
                ("its place turned off", lambda n, **more: self.send("/game/places/weekly", on="off", **more), "yes", [8])]:
            with self.subTest(how):
                locks.remove(None)
                number = quests.save(None, {"place": "weekly", "goals": [{"what": "clear"}]})["id"]
                locks.save(["song:5", "song:6", "song:7"], {"rules": by(number)})
                # One with another way to open it is nobody's to lose.
                locks.save(["song:8"], {"rules": [*by(number), {"type": "level", "value": 20}], "mode": "any"})
                page = html.unescape(self.page("/game"))
                self.assertIn("Only this quest opens: Made 5, Made 6, Made 7", html.unescape(page))
                self.assertIn('data-ask-more="Only these quests open: Made 5, Made 6, Made 7"', page)
                said = html.unescape(send(number, **({"free": free} if free else {})))
                self.assertEqual([i["id"] for i in locks.listed()["items"]], kept)
                if free:
                    self.assertIn("Unlocked 3 songs too.", said)
                    self.assertNotIn("Nothing opens it", self.page("/game"))
                else:
                    # Left locked it is a fault on the Game page, on its song and on a player's page.
                    for path in ("/game", "/songs", "/players/1"):
                        self.assertIn("Nothing opens it", self.page(path), path)
                    self.assertIn("its quest was deleted", self.page("/game"))
                for q in self.place("weekly")["quests"]:
                    quests.delete(q["id"])

    def test_more_names_than_a_question_has_room_for(self):
        number = quests.save(None, {"place": "weekly", "goals": [{"what": "clear"}]})["id"]
        locks.save([f"song:{n}" for n in range(1, 8)], {"rules": [{"type": "quest", "value": number}]})
        self.assertIn('data-ask-more="Only these quests open: Made 1, Made 2, Made 3 and 4 more"', self.page("/game"))

    # ------------------------------------------------------------------------------------------------ mails

    def test_a_mail_with_a_gift_and_a_picture(self):
        page = self.send("/game/mails", line_en="Dawn", line_ko="", text_en="Good morning", text_ko="", gift="max", gift_max="5,000", who="some", player=["1", "3"], days="14", toast="1",
                         picture=(io.BytesIO(base64.b64decode(admin_db.PNG)), "dawn.png"))
        self.assertIn("Dawn", page)
        mail, = mails.listed()["items"]
        self.assertEqual((mail["line"], mail["gift"]["type"], mail["gift"]["value"], mail["to"], mail["notice"], mail["picture"]),
                         ({"ko": "Dawn", "en": "Dawn"}, "max", 5000, 2, True, {"width": 1, "height": 1, "digest": mail["picture"]["digest"]}))
        self.assertEqual(round((mail["until"] - mail["from"]) / DAY), 14)
        answer = self.server.client.get(f"{BASE}/game/mails/{mail['id']}/picture")
        self.assertEqual((answer.status_code, answer.mimetype, answer.headers["X-Content-Type-Options"]), (200, "image/webp", "nosniff"))
        self.assertEqual(hashlib.sha256(answer.get_data()).hexdigest()[:16], mail["picture"]["digest"])
        self.assertIn(f"/game/mails/{mail['id']}/picture?v={mail['picture']['digest']}", page)
        self.assertEqual(self.server.client.get(f"{BASE}/game/mails/99/picture").status_code, 404)
        # Who opened it, and who has not.
        self.server.put("INSERT INTO PlayerMail (mail_id, guid, opened_at, how) VALUES (?, ?, ?, 'game')", [(mail["id"], 3, int(time.time()))])
        self.assertEqual(re.findall(r"<b>(P\d)</b>", self.page(f"/game/mails/{mail['id']}/people")), ["P3", "P1"])
        self.send("/game/mails", mail=str(mail["id"]), action="back")
        self.assertEqual(mails.listed()["items"][0]["state"], "taken_back")

    def test_what_a_mail_is_refused_for_stands_at_its_field(self):
        good = {"line_en": "Dawn", "who": "all", "days": "7", "tongue": "en"}
        for field, words, changed in [
                ("line_en", "Write the line", {"line_en": " "}),
                ("text_en", "lines", {"text_en": "x\n" * 20}),
                ("gift_max", "whole number", {"gift": "max", "gift_max": "0"}),
                ("gift_song", "nothing of that number", {"gift": "song", "gift_song": "77"}),
                ("find", "Pick 1 to", {"who": "some"}),
                ("days", "A mail waits", {"days": "900"}),
                ("at", "already past", {"when": "at", "at": "2020-12-01T18:00"}),
                ("at", "A time is a day", {"when": "at", "at": "soon"}),
                ("picture", "cannot be read as a picture", {"picture": (io.BytesIO(b"words"), "notes.png")})]:
            with self.subTest(field):
                found = self.wrong(self.send("/game/mails", quiet=True, **{**good, **changed}))
                self.assertEqual((found[0], found[1]), ("mail-form", field))
                self.assertIn(words, found[2])
        self.assertEqual(mails.listed()["items"], [])

    def test_a_planned_mail_is_changed_then_not_sent_and_off_the_list(self):
        at = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 5 * DAY))
        self.send("/game/mails", line_en="Dawn", line_ko="", text_en="", text_ko="", gift="max", gift_max="500", who="some", player=["1", "3"], days="14", when="at", at=at,
                  picture=(io.BytesIO(base64.b64decode(admin_db.PNG)), "dawn.png"))
        mail, = mails.listed()["items"]
        values = next(json.loads(html.unescape(one)) for one in re.findall(r'data-values="([^"]*)"', self.page("/game")) if '&#34;mail&#34;' in one or '"mail"' in html.unescape(one))
        self.assertEqual([values[part] for part in ("mail", "line_en", "line_ko", "gift", "gift_max", "who", "player", "days", "when", "at", "picture_kept")],
                         [mail["id"], "Dawn", "", "max", 500, "some", [1, 3], 14, "at", at, "1"])
        # Sent back with other words: the same mail, its picture as it was.
        form = {name: value if isinstance(value, list) else str(value) for name, value in values.items() if name not in ("own", "picture_at")}
        self.send("/game/mails", **{**form, "line_en": "Dusk", "player": ["1", "3"]})
        changed, = mails.listed()["items"]
        self.assertEqual((changed["id"], changed["line"]["en"], changed["picture"], changed["gift"], changed["from"], changed["state"]),
                         (mail["id"], "Dusk", mail["picture"], mail["gift"], mail["from"], "later"))
        # Its picture taken out, and a file that is none refused at its field.
        self.assertEqual(self.wrong(self.send("/game/mails", quiet=True, **{**form, "player": ["1"], "picture": (io.BytesIO(b"words"), "notes.png")}))[1], "picture")
        self.send("/game/mails", **{**form, "player": ["1"], "picture_kept": ""})
        self.assertIsNone(mails.listed()["items"][0]["picture"])
        # Not sent: it stays in the list and says so, then goes from it; the card has what was sent alone.
        self.assertIn("Not sent", self.send("/game/mails", mail=str(mail["id"]), action="stop"))
        self.assertEqual(mails.listed()["items"][0]["state"], "not_sent")
        self.assertNotIn('class="mails"', self.page("/game"))
        self.send("/game/mails", mail=str(mail["id"]), action="remove")
        self.assertEqual(mails.listed()["items"], [])

    def test_who_a_mail_was_for_after_they_are_deleted(self):
        self.send("/game/mails", line_en="To two", who="some", player=["1", "2"], days="7")
        said = lambda: game_page.who_said(self.now(), {"who": "some", "players": [1, 2]})
        with admin.app.test_request_context():
            self.assertEqual(said(), "2 players")
        for number, words in ((1, "P2"), (2, "Deleted players")):
            self.server.put("DELETE FROM Member WHERE guid = ?", [(number,)])
            with admin.app.test_request_context():
                self.assertEqual(said(), words)
        # And the pages still open.
        self.assertIn("To two", self.page("/game"))

    def test_the_welcome_mail_and_ones_own_in_its_place(self):
        self.send("/game/welcome", on="on")
        self.assertEqual([(m["set"], m["state"]) for m in mails.listed()["items"]], [("welcome", "on")])
        self.send("/game/mails", line_en="Hi", who="new", welcome="1", days="7")
        # New players get one of the two, and it waits for whoever comes.
        self.assertEqual([(m["set"], m["who"], m["until"]) for m in mails.listed()["items"] if m["state"] == "on"], [(None, "new", None)])

    def test_a_mail_without_a_text_says_its_line_and_gift(self):
        mails.send({"line": {"en": "Thanks"}, "gift": {"type": "max", "value": 3000}})
        self.assertIn('<p class="gw-text">Thanks\n3,000 MAX POINT</p>', self.page("/game"))

    # ------------------------------------------------------------------------------------------------ locks

    def test_a_locks_form_gives_back_what_it_was_filled_with(self):
        k = self.now()
        for rule in RULES:
            for more in ({"mode": "any", "from_at": None, "until_at": None, "keep_played": 1}, {"mode": "all", "from_at": None, "until_at": 1893456000, "keep_played": 0}):
                lock = {"rules": [rule], **more}
                # As it is on song 3, so that a record or plays on song 3 are "on this song".
                form = self.filled(game_page.lock_values(lock, 3))
                self.assertEqual(game_page.lock_form(form, k, 3), lock, rule)

    def test_songs_locked_changed_and_opened(self):
        page = self.send("/game/locks", page="songs", action="lock", target="song:1 song:2", rule="max", max="5,000", keep_played="1")
        self.assertIn("5,000 MAX POINT", page)
        self.assertIn('id="songs-list"', page)
        one = locks.listed()["items"][0]
        self.assertEqual((one["rules"], one["mode"], one["keep_played"]), ([{"type": "max", "value": 5000}], "any", True))
        self.send("/game/locks", action="lock", target=["song:1", "chart:21"], rule=["level", "plays"], level="30", plays="5", mode="any")
        self.assertEqual({(i["kind"], i["id"]): [r["type"] for r in i["rules"]] for i in locks.listed()["items"]},
                         {("song", 1): ["level", "plays"], ("song", 2): ["max"], ("chart", 21): ["level", "plays"]})
        self.send("/game/locks", action="open", target="song:1 song:2")
        self.assertEqual([(i["kind"], i["id"]) for i in locks.listed()["items"]], [("chart", 21)])
        self.send("/game/locks", action="open-all")
        self.assertEqual(locks.listed()["items"], [])

    def test_a_record_asked_on_each_song_itself(self):
        self.send("/game/locks", action="lock", target="chart:10 chart:11 chart:20", rule="record", record_what="clear", record_on="this")
        self.assertEqual({(i["kind"], i["id"]): i["rules"][0]["song"] for i in locks.listed()["items"]}, {("chart", 10): 1, ("chart", 11): 1, ("chart", 20): 2})

    def test_what_a_lock_is_refused_for_stands_at_its_field(self):
        for field, words, changed in [
                ("record_count", "to play here", {"rule": "record", "record_what": "clear", "record_on": "any", "record_count": "400"}),
                ("mode", "cannot stand among", {"rule": ["level", "given"], "mode": "all"}),
                ("mode", "one price", {"rule": ["max", "q"], "mode": "all"}),
                ("quest", "There is no quest", {"rule": "quest", "quest": "9"}),
                ("time_until", "The end is before", {"rule": "level", "time": "set", "time_from": "2030-12-10T18:00", "time_until": "2030-12-01T18:00"}),
                ("time_until", "already past", {"rule": "level", "time": "set", "time_until": "2020-12-01T18:00"}),
                # Asked to be played while it is locked: at the song picked, at which songs, at how many, whichever asks for it.
                ("record_song", "cannot be played while it is locked", {"rule": ["record", "plays"], "record_what": "clear", "record_on": "song", "record_song": "1", "plays": "5", "plays_on": "any"}),
                ("plays_song", "cannot be played while it is locked", {"rule": ["record", "plays"], "record_what": "clear", "record_count": "1", "plays": "5", "plays_on": "song", "plays_song": "1"}),
                ("record_on", "cannot be played while it is locked", {"rule": "record", "record_what": "clear", "record_on": "this"}),
                ("record_count", "Other songs that fit: ", {"rule": "record", "record_what": "clear", "record_on": "any", "record_count": "ALL"}),
                ("", "for songs alone", {"rule": "max", "target": "chart:21"}),
                ("", "Pick 1 to", {"rule": "level", "target": ""})]:
            if changed.get("record_count") == "ALL":
                changed["record_count"] = str(len({song for song, *_ in self.now().known.playable["charts"].values()}))
            with self.subTest(field=field, words=words):
                found = self.wrong(self.send("/game/locks", quiet=True, **{"action": "lock", "target": "song:1", **changed}))
                self.assertEqual((found[0], found[1]), ("lock-form", field))
                self.assertIn(words, found[2])
                # The same is said while the form is filled in, of something that is ticked.
                if changed.get("target", "song:1"):
                    look = self.send("/game/locks/look", **{"target": "song:1", **changed})
                    self.assertEqual(json.loads(html.unescape(re.search(r'data-look-wrong="([^"]*)"', look).group(1)))["field"], field)
        self.assertEqual(locks.listed()["items"], [])

    def test_a_lock_that_leaves_something_closed_for_good_is_refused_at_what_it_asks_for(self):
        quest = str(quests.save(None, {"place": "weekly", "goals": [{"what": "clear", "song": 3}]})["id"])
        locks.save(["song:1"], {"rules": [{"type": "record", "what": "clear", "song": 2}]})
        whole = " ".join(f"song:{s['song_id']}" for s in SONGS)
        for field, named, sent in [
                ("record_song", "Made 2, Made 1", {"target": "song:2", "rule": "record", "record_what": "clear", "record_on": "song", "record_song": "1"}),
                ("plays_song", "Made 2, Made 1", {"target": "song:2", "rule": "plays", "plays": "5", "plays_on": "song", "plays_song": "1"}),
                ("quest", "Made 3", {"target": "song:3", "rule": "quest", "quest": quest}),
                ("level", "Made 1, Made 2, Made 3 and 27 more", {"target": whole, "rule": "level", "level": "20"}),
                ("", "Made 1", {"target": "song:2", "rule": "nobody"})]:
            with self.subTest(field=field, named=named):
                self.assertEqual(self.wrong(self.send("/game/locks", quiet=True, action="lock", **sent)), ("lock-form", field, f"With this condition nobody could ever open: {named}."))
                self.assertEqual(json.loads(html.unescape(re.search(r'data-look-wrong="([^"]*)"', self.send("/game/locks/look", **sent)).group(1)))["field"], field)
        self.assertEqual(len(locks.listed()["items"]), 1)

    def test_what_was_unlocked_is_locked_again_by_its_line(self):
        locks.save(["song:1", "song:2"], {"rules": [{"type": "max", "value": 700}], "keep_played": True})
        locks.save(["chart:21"], {"rules": [{"type": "level", "value": 20}]})
        had = [(i["kind"], i["id"], i["rules"], i["keep_played"]) for i in locks.listed()["items"]]
        page = self.send("/game/locks", action="open-all")
        self.assertEqual(locks.listed()["items"], [])
        kept = html.unescape(re.search(r'data-undo.*?name="locks" value="([^"]*)"', page, re.S).group(1))
        # It is said once: the page's next look has no such line.
        self.assertNotIn("data-undo", re.sub(r"<script[\s\S]*?</script>", "", self.page("/game")))
        self.send("/game/locks", action="again", locks=kept)
        self.assertEqual([(i["kind"], i["id"], i["rules"], i["keep_played"]) for i in locks.listed()["items"]], had)
        # What somebody locked meanwhile stays as they have it, and what is no such list locks nothing.
        self.send("/game/locks", action="open-all")
        locks.save(["song:1"], {"rules": [{"type": "level", "value": 9}]})
        self.send("/game/locks", action="again", locks=kept)
        self.assertEqual(next(i["rules"] for i in locks.listed()["items"] if i["id"] == 1), [{"type": "level", "value": 9}])
        self.send("/game/locks", action="again", locks="nothing")

    def test_what_another_admin_changed_is_not_written_over_unseen(self):
        number = str(quests.save(None, {"place": "weekly", "goals": [{"what": "clear"}], "words": {"name": {"en": "Before"}}})["id"])
        mail = str(mails.send({"line": {"en": "Later"}, "from": int(time.time()) + DAY})["id"])
        locks.save(["song:1"], {"rules": [{"type": "level", "value": 20}]})
        page = self.page("/game")
        quests.save(int(number), {"words": {"name": {"en": "Theirs"}}})
        quests.set_place("weekly", hour="7")
        mails.change(int(mail), {"line": {"en": "Theirs"}})
        locks.save(["song:1"], {"rules": [{"type": "level", "value": 30}]})
        quest = {"quest": number, "place": "weekly", "what_0": "clear", "count_0": "1", "who": "all", "turn": "stay", "name_en": "Mine"}
        theirs = {"/game/quests": ("quest-form", quest, f"quest:{number}", lambda: self.quest(int(number))["name"]["en"]),
                  "/game/mails": ("mail-form", {"mail": mail, "line_en": "Mine", "who": "all", "days": "7", "when": "at", "at": time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + DAY))}, f"mail:{mail}", lambda: mails.listed()["items"][0]["line"]["en"]),
                  "/game/locks": ("lock-form", {"action": "lock", "target": "song:1", "rule": "level", "level": "40"}, "song:1", lambda: locks.listed()["items"][0]["rules"][0]["value"])}
        for path, (form, fields, name, now) in theirs.items():
            with self.subTest(path):
                had = now()
                answer = self.send(path, quiet=True, seen=self.seen(page, name), **fields)
                self.assertEqual(self.wrong(answer), (form, "", "Another admin changed this meanwhile, so it was left as it is. Press again to keep yours."))
                self.assertEqual(now(), had)
                # With what the answer's page has of it, the second press keeps it.
                self.send(path, quiet=True, seen=self.seen(answer, name), **fields)
                self.assertIn(now(), ("Mine", 40))
        # What goes asks the same: a quest deleted, a place turned off, everything unlocked.
        for path, fields, name in [("/game/quests", {"quest": number, "action": "delete"}, f"quest:{number}"), ("/game/places/weekly", {"on": "off"}, "place:weekly"),
                                   ("/game/locks", {"action": "open-all"}, "locks"), ("/game/mails", {"mail": mail, "action": "stop"}, f"mail:{mail}")]:
            with self.subTest(path, gone=True):
                self.assertIn("Another admin changed this meanwhile", html.unescape(self.send(path, seen=self.seen(page, name), **fields)))
        self.assertTrue(self.quest(int(number))["on"])
        self.assertEqual((len(locks.listed()["items"]), mails.listed()["items"][0]["state"]), (1, "later"))

    def test_a_gift_that_everybody_has_says_so(self):
        locks.save(["song:5", "item:30001"], {"rules": [{"type": "given"}]})
        page = self.page("/game")
        songs = dict(re.findall(r'<li role="option" tabindex="-1" data-id="(\d+)"(.*?)</li>', page, re.S))
        self.assertIn("Open to everybody", songs["6"])
        self.assertNotIn("Open to everybody", songs["5"])
        self.assertRegex(page, r'<option value="30001">[^<·]*</option>')

    def test_a_lock_as_it_is_filled_in(self):
        self.server.put("UPDATE PlayerState SET exp = ? WHERE guid = 1", [(admin.game.level_exp(50),)])
        look = self.send("/game/locks/look", target="song:2", rule="level", level="20")
        self.assertIn("LV.20", look)
        self.assertIn("Once locked, 1 of 5 players can still open it", re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", look)))

    def test_a_songs_charts_and_what_a_play_costs(self):
        locks.save([{"kind": "chart", "id": 10}], {"rules": [{"type": "level", "value": 20}], "mode": "any"})
        sheet = self.send("/game/charts/look", target="song:1")
        self.assertIn("chart:10", sheet)
        self.assertIn("300 MAX", sheet)
        self.assertIn("2 songs", self.send("/game/charts/look", target=["song:1", "song:2"]))
        self.assertEqual(self.server.client.post(BASE + "/game/charts/look", data={"csrf": self.csrf, "target": "song:99"}).status_code, 404)
        price = lambda chart: next((p["price"] for p in locks.prices() if p["chart"] == chart), None)
        self.send("/game/prices", page="songs", action="set", target="chart:10 chart:11", price="700")
        self.assertEqual((price(10), price(11)), (700, 700))
        self.send("/game/prices", page="songs", action="own", target="chart:11")
        self.assertEqual(price(11), 300)
        found = self.wrong(self.send("/game/prices", quiet=True, page="songs", action="set", target="chart:10", price=""))
        self.assertEqual((found[0], found[1]), ("price-panel", "price"))

    def test_the_songs_are_listed_while_the_database_is_away(self):
        with mock.patch.object(game_page, "Now", side_effect=sqlite3.OperationalError("unable to open database file")):
            page = self.page("/songs")
        self.assertIn("Made 1", page)
        self.assertNotIn('id="lock-sheet"', page)
        self.assertNotIn('name="target"', page)

    def test_the_songs_pictures_at_each_address_of_the_pages(self):
        name = SONGS[0]["name"]
        # Through the server the site's own address; on the pages' own port, which has none of the server's others, one of theirs.
        self.server.client.set_cookie("opendmtq_lang", "en")
        through = self.server.client.get(BASE + "/songs", headers={"X-Forwarded-Host": "192.168.1.10:8791"}).get_data(as_text=True)
        self.assertIn(f'src="/viewImg/eye/{name}.png"', through)
        self.assertNotIn("/jacket", through)
        own = self.page("/songs")
        self.assertIn(f'src="{BASE}/songs/1/jacket"', own)
        self.assertNotIn("/viewImg/", own + self.page("/game"))
        # None yet; then the game's own, in the added songs' folder or the imported one; then the small copy.
        self.page("/songs/1/jacket", code=404)
        for path in (f"none/web/viewImg/eye/{name}.png", f"custom/web/viewImg/eye/{name}.png", f"custom/thumbs/{name}.jpg"):
            os.makedirs(os.path.dirname(self.server.path(path)), exist_ok=True)
            self.server.write(path, path)
            self.assertEqual(self.page("/songs/1/jacket"), path)
        self.page("/songs/999/jacket", code=404)
        # Not without a sign-in, and not for a name that leads elsewhere.
        self.assertIn("/login", admin.app.test_client().get(BASE + "/songs/1/jacket").headers["Location"])
        self.assertIsNone(admin.site.jacket_file({"name": "../../songs"}))

    def test_a_quest_that_was_deleted_still_stands_on_its_song(self):
        number = quests.save(None, {"place": "weekly", "goals": [{"what": "clear"}]})["id"]
        locks.save([{"kind": "song", "id": 5}], {"rules": [{"type": "quest", "value": number}], "mode": "any"})
        quests.delete(number)
        for page in ("/game", "/songs"):
            shown = self.page(page)
            self.assertIn('class="no-way"', shown)
            # Its sheet has it still, to keep and not to choose.
            self.assertIn(f'<option value="{number}" hidden>A deleted quest</option>', shown)
            self.assertIn('<label class="pick-tile" data-had="quests-all" hidden><input type="checkbox" name="rule" value="quest"', shown)
        # A level beside it, as the sheet sends it, and a song of another lock that was removed.
        form = self.filled(game_page.lock_values(locks.listed()["items"][0] | {"from_at": None, "until_at": None}, 5))
        self.send("/game/locks", action="lock", target="song:5", **{**form, "rule": ["quest", "level"], "level": "20"})
        self.assertEqual(locks.listed()["items"][0]["rules"], [{"type": "quest", "value": number}, {"type": "level", "value": 20}])
        locks.save(["song:6"], {"rules": [{"type": "plays", "value": 5, "song": 7}]})
        self.server.write("custom/songList.json", json.dumps([s for s in SONGS if s["song_id"] != 7]))
        self.assertRegex(self.page("/game"), '<li role="option" tabindex="-1" data-id="7" data-gone data-k="song 7"><span class="gj-none"><svg.*?</svg></span><b>Song 7</b></li>')
        self.send("/game/locks", action="lock", target="song:6", rule=["plays", "level"], plays="5", plays_on="song", plays_song="7", level="30")
        self.assertEqual(locks.listed()["items"][1]["rules"], [{"type": "plays", "value": 5, "song": 7}, {"type": "level", "value": 30}])

    # ------------------------------------------------------------------------------------------------ a player's page, older apps

    def test_something_opened_and_closed_for_one_player(self):
        locks.save([{"kind": "song", "id": 1}, {"kind": "chart", "id": 21}], {"rules": [{"type": "level", "value": 20}], "mode": "any"})
        state = lambda: {(i["kind"], i["id"]): (i["state"], i["hand"]) for i in locks.player_locks(2)["items"]}
        seen = re.search(r'/players/2/locks\?seen=([^&"]*)&amp;target=', self.page("/players/2")).group(1)
        page = self.send(f"/players/2/locks?seen={seen}&target=song:1", action="open")
        self.assertIn("Made 1", page)
        self.assertEqual(state(), {("song", 1): ("open", True), ("chart", 21): ("closed", False)})
        # One without a lock closed for them alone, and left to itself again.
        self.send(f"/players/2/locks?seen={seen}&target=song:7", action="closed")
        self.assertEqual(state()[("song", 7)], ("closed", True))
        self.send(f"/players/2/locks?seen={seen}&target=song:7", action="rule")
        self.assertNotIn(("song", 7), state())
        # The number is somebody else's by now: nothing changes.
        self.server.put("UPDATE Member SET nickname = ?, udid = ? WHERE guid = ?", [("Other", "phone-of-another", "2")])
        self.send(f"/players/2/locks?seen={seen}&target=chart:21", action="open")
        self.assertEqual(state()[("chart", 21)], ("closed", False))
        self.assertIn("Other", self.page("/players"))

    def test_a_mail_to_one_player_from_their_page(self):
        page = self.send("/game/mails", page="player:2", who="some", player="2", line_en="For you", days="7")
        self.assertIn('id="player-locks"', page)
        self.assertIn("For you", page)
        self.assertEqual([(m["who"], [p["id"] for p in m["players"]]) for m in mails.listed()["items"]], [("some", [2])])

    def test_whose_app_shows_none_of_it(self):
        self.assertNotIn('class="card app-line"', self.page("/game"))
        self.send("/game/places/game", on="on")
        self.server.put("UPDATE Member SET puid = 'p' || guid WHERE udid <> ?", [("",)])
        # Player 4 has not signed in for a month.
        self.server.put("INSERT INTO PlayerDevice (puid, kind, at, app) VALUES (?, 'phone', ?, ?)",
                        [(f"p{n}", int(time.time()) - days * DAY, app) for n, days, app in ((1, 1, 1), (2, 2, 0), (3, 3, 0), (4, 40, 0))])
        with_old = self.page("/game")
        said = html.unescape(re.search(r'class="card app-line"[\s\S]*?</section>', with_old).group(0))
        self.assertIn("P3, P2", said)
        self.assertNotIn("P4", said)


if __name__ == "__main__":
    unittest.main()
