"""Tests for the setup pages (admin/setup.py): the one-time sign-in the host program opens them with, the game's files
found and picked on this PC, the import, the address and its restart, the players' accounts and the app.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import collections
import html
import json
import ntpath
import os
import re
import shutil
import sqlite3
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

from opendmtq_tools import importer
from tests.test_admin import HAVE_FLASK, HOST, Install, old_game_database
from tests.test_data_move import put_provider

if HAVE_FLASK:
    from opendmtq_tools import admin
    from opendmtq_tools.admin import setup

BASE = "/opendmtq/admin"


class HostInstall(Install):
    """The admin pages as a host install runs them: on the server PC, with its settings file, its run folder and a home
    folder of its own (where the game's files are looked for)."""

    def __init__(self, host_install=True):
        super().__init__()
        self.host_install = host_install
        for d in ("run", "home/Downloads", "home/Desktop", "apk/base"):
            os.makedirs(self.path(d), exist_ok=True)
        self.write(".env", f"# The owner's own note stays.\nPUBLIC_HOST={HOST}\nADMIN_PASSWORD=pw\n")
        old_game_database(self.path("state/dmtq.db3"), [])

    def __enter__(self):
        super().__enter__()
        self._setup = mock.patch.multiple(
            setup, HOST_INSTALL=self.host_install, ENV_FILE=self.path(".env"), RUN_DIR=self.path("run"),
            SIGNIN_FILE=self.path("run/signin.token"))
        self._setup.start()
        # A file written as apk/base/client.apk stands for the original client (test_clients looks at real ones); what
        # the pages kept of the last look goes with the test.
        def inspect(path):
            if os.path.basename(path) == "client.apk":
                return {"kind": "original", "version": "1.3.4", "hosts": [], "known": True}
            return {"kind": "not the game", "version": None, "hosts": [], "known": False}
        # The patcher's own name for it, and the import's.
        self._client = mock.patch.multiple(setup.patch_apk, inspect=inspect)
        self._client_import = mock.patch.multiple(setup.importer, inspect=inspect)
        self._client.start()
        self._client_import.start()
        setup._base.update(key=None, client=None)
        setup._what.clear()
        # Where expanduser("~") points: the folders setup looks in.
        self._home = mock.patch.dict(os.environ, {"HOME": self.path("home"), "USERPROFILE": self.path("home")})
        self._home.start()
        return self

    def __exit__(self, *exc):
        self._home.stop()
        self._client_import.stop()
        self._client.stop()
        self._setup.stop()
        return super().__exit__(*exc)

    def key(self, key="KEY-1234567890", age=0):
        """A one-time sign-in in the run folder, as the host program writes it, made age seconds ago."""
        path = self.path("run/signin.token")
        self.write("run/signin.token", key)
        then = time.time() - age
        os.utime(path, (then, then))
        return key

    def csrf(self):
        """The form token of this browser's session (signed in first)."""
        self.client.get(BASE + "/setup")
        with self.client.session_transaction(path=BASE + "/") as sess:
            return sess["csrf"]

    def page(self, url, **kw):
        return self.client.get(url, **kw).get_data(as_text=True)


def game_folder(root):
    """A folder of the client data and the song data as an archive of them unpacks: the patch folder and the song
    list."""
    os.makedirs(os.path.join(root, importer.HOST, "patch", "phone_new"))
    os.makedirs(os.path.join(root, "_info"))
    with open(os.path.join(root, "_info", "songList.json"), "w", encoding="utf-8") as f:
        f.write("[]")
    return root


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OneTimeSignInTest(unittest.TestCase):
    """The host program opens the browser signed in: a key in the run folder, taken once, from this PC only."""

    def test_its_sign_in_ends_with_a_new_password(self):
        # The sign-in it makes keeps the stamp of the owner's password, as the sign-in page's does: a new password (the
        # command line's, taken at the service's next start) ends it. Before, it kept none and lasted.
        with HostInstall() as inst:
            inst.client.get(BASE + f"/setup/start?key={inst.key()}")
            self.assertEqual(inst.client.get(BASE + "/setup").status_code, 200)
            with inst.client.session_transaction(BASE + "/") as s:
                self.assertEqual(s.get("pw"), admin.auth.owner_stamp())
            with mock.patch.object(admin.core, "PASSWORD", "a-new-one-12"):
                r = inst.client.get(BASE + "/setup")
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])

    def test_the_key_signs_in_once(self):
        with HostInstall() as inst:
            key = inst.key()
            r = inst.client.get(BASE + f"/setup/start?key={key}")
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.headers["Location"].endswith(BASE + "/setup"), r.headers["Location"])
            self.assertIn("Set up your server", inst.page(BASE + "/setup"))
            # Used up: the file is gone, and a second browser gets the sign-in page with the reason.
            self.assertFalse(os.path.exists(inst.path("run/signin.token")))
            other = admin.app.test_client()
            r = other.get(BASE + f"/setup/start?key={key}")
            self.assertIn("/login", r.headers["Location"])
            self.assertIn("That sign-in link was used already", other.get(r.headers["Location"]).get_data(as_text=True))

    def test_the_key_can_name_the_step_to_open(self):
        with HostInstall() as inst:
            r = inst.client.get(BASE + f"/setup/start?key={inst.key()}&step=players")
            self.assertTrue(r.headers["Location"].endswith(BASE + "/setup?step=players"), r.headers["Location"])

    def test_a_wrong_or_old_key_or_another_pc_does_not_sign_in(self):
        with HostInstall() as inst:
            inst.key("RIGHT-KEY")
            self.assertIn("/login", inst.client.get(BASE + "/setup/start?key=WRONG").headers["Location"])
            # A wrong key leaves the right one for the right link.
            self.assertTrue(os.path.exists(inst.path("run/signin.token")))
            self.assertIn("/login", inst.client.get(BASE + "/setup/start").headers["Location"])
            # From a phone on the network: the key is for the browser on the server PC.
            r = inst.client.get(BASE + "/setup/start?key=RIGHT-KEY", environ_base={"REMOTE_ADDR": "192.168.0.20"})
            self.assertIn("/login", r.headers["Location"])
            # Older than an hour: refused, and gone.
            inst.key("OLD-KEY", age=setup.SIGNIN_LIFE + 5)
            self.assertIn("/login", inst.client.get(BASE + "/setup/start?key=OLD-KEY").headers["Location"])
            self.assertFalse(os.path.exists(inst.path("run/signin.token")))
            # None of it signed in.
            self.assertIn("/login", inst.client.get(BASE + "/setup").headers["Location"])

    def test_from_another_pc_the_link_says_where_it_works_and_stays_usable(self):
        with HostInstall() as inst:
            inst.key("RIGHT-KEY")
            away = {"REMOTE_ADDR": "192.168.0.20"}
            r = inst.client.get(BASE + "/setup/start?key=RIGHT-KEY", environ_base=away)
            self.assertIn("works only on the server PC", inst.page(r.headers["Location"], environ_base=away))
            # Not used up: the browser on the server PC still signs in with it.
            self.assertEqual(inst.client.get(BASE + "/setup/start?key=RIGHT-KEY").status_code, 302)
            self.assertFalse(os.path.exists(inst.path("run/signin.token")))
            self.assertEqual(inst.client.get(BASE + "/setup").status_code, 200)

    def test_a_key_with_other_characters_is_a_wrong_key_not_an_error(self):
        with HostInstall() as inst:
            inst.key("RIGHT-KEY")
            r = inst.client.get(BASE + "/setup/start?key=%ED%82%A4")
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])

    def test_in_a_container_there_is_no_key_to_sign_in_with(self):
        with HostInstall(host_install=False) as inst:
            r = inst.client.get(BASE + f"/setup/start?key={inst.key()}")
            self.assertIn("/login", r.headers["Location"])

    def test_the_setup_pages_need_a_sign_in_but_the_restarts_question(self):
        with HostInstall() as inst:
            for url in ("/setup", "/setup?step=app"):
                self.assertIn("/login", inst.client.get(BASE + url).headers["Location"], url)
            r = inst.client.post(BASE + "/setup/import", data={"path": "/"})
            self.assertNotEqual(r.status_code, 200)
            # Which process answers: nothing more, and it changes with a restart.
            r = inst.client.get(BASE + "/setup/ping")
            self.assertEqual(r.get_json(), {"instance": setup.STARTED})


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class StepsTest(unittest.TestCase):
    """Four steps, the first one not done opened by default, and the status page asking until all are done."""

    def test_a_new_server_opens_at_the_files_and_the_status_page_asks_for_the_setup(self):
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/setup")
            self.assertIn("The game's files", page)
            self.assertIn('aria-current="step"', page)
            self.assertIn("The server is not set up yet. Next step: Game files.", inst.page(BASE + "/"))
            # A step can be opened again by its name; an unknown one is the first left.
            self.assertIn("The address phones use", inst.page(BASE + "/setup?step=address"))
            self.assertIn("The game's files", inst.page(BASE + "/setup?step=nothing"))

    def test_a_server_with_everything_says_so_and_the_status_page_stops_asking(self):
        with HostInstall() as inst, mock.patch.object(admin.songs, "has_game_data", lambda: True):
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.sign_in()
            admin.auth.account_create("player1", "secret-1")
            self.assertEqual(setup.steps_done(), {"files": True, "address": True, "players": True, "app": True})
            page = inst.page(BASE + "/setup")
            self.assertIn("Your server is set up.", page)
            self.assertIn(f"The app for {HOST} is ready.", page)
            self.assertNotIn("not set up yet", inst.page(BASE + "/"))

    def test_game_data_with_files_missing_is_not_done_and_says_what_to_do(self):
        # The files given lacked some of the game's own: the game would stop at its start without a word.
        with HostInstall() as inst, mock.patch.object(admin.songs, "has_game_data", lambda: True):
            inst.write("apk/base/client.apk", "PK")
            inst.write("custom/missing-game-files.json", json.dumps(["dlc/d_screens.unity3d", "dlc/d_icons.unity3d"]))
            inst.sign_in()
            self.assertFalse(setup.steps_done()["files"])
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("2 of its files are missing (dlc/d_screens.unity3d, ...)", page)
            self.assertIn("Import the client data again.", page)

    def test_a_server_waiting_for_its_files_is_pointed_to_the_setup_not_called_down(self):
        waiting = {"ok": False, "game_data": False, "database": True, "writable": True, "songs": 0, "host": HOST}
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: waiting):
            inst.sign_in()
            page = inst.page(BASE + "/players")
            self.assertIn("The game cannot start yet:", page)
            self.assertIn(f'href="{BASE}/setup?step=files">Import them in the setup</a>', page)
            self.assertNotIn("OFFLINE", page)
            self.assertNotIn("site-alert down", page)
            # The Status page says it once, as the setup's next step with its button, and its tile.
            page = inst.page(BASE + "/")
            self.assertIn('<span class="num warnc">No game files</span>', page)
            self.assertIn("Next step: Game files.", page)
            self.assertNotIn("The game cannot start yet", page)
            self.assertNotIn("OFFLINE", page)
            # The setup's own pages say it in their first step.
            self.assertNotIn("The game cannot start yet", inst.page(BASE + "/setup?step=files"))
        # A database that cannot be written is a problem whatever else is missing.
        broken = dict(waiting, writable=False)
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: broken):
            inst.sign_in()
            page = inst.page(BASE + "/")
            self.assertIn("site-alert down", page)
            self.assertIn("OFFLINE", page)

    def test_an_app_for_another_address_is_not_the_app_step_done(self):
        with HostInstall() as inst:
            inst.app_for("192.168.0.99")
            self.assertFalse(setup.app_ready())
            inst.app_for(HOST)
            self.assertTrue(setup.app_ready())


# A game server that answers and waits for the game's files alone: a new server, before its setup's first step.
WAITING = {"ok": False, "game_data": False, "database": True, "writable": True, "songs": 0, "players": 0,
           "patch": "1.003.005", "host": HOST}


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class NewServerPagesTest(unittest.TestCase):
    """A new server's own pages before and through its setup: what each says, once, in the page's words, and nothing
    offered that cannot work yet (ADM-500 to ADM-503)."""

    def test_a_new_servers_status_page_says_no_app_yet_in_its_words(self):
        # The builder at a new server's first start, before anything is imported, as it leaves build.json (ADM-500).
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: WAITING):
            inst.status(state="failed", error="no base APK in data/apk/base; run ./opendmtq import <folder> first")
            inst.sign_in()
            for lang in ("en", "ko"):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/")
                # Not the builder's English, anywhere on the page, nor a failure's red.
                self.assertNotIn("no base APK", page)
                tile = re.search(r'<span class="lbl">(?:App|앱)</span><span class="num([^"]*)">', page)
                self.assertIsNotNone(tile, page)
                self.assertEqual(tile.group(1), " warnc")
                # The App card says where the client comes from, the setup's own line with its way there, and offers no
                # build that cannot start.
                self.assertIn(f'href="{BASE}/setup?step=files"', page)
                self.assertNotIn(f'<a class="btn btn-primary" href="{BASE}/app">', page)
            inst.client.set_cookie("opendmtq_lang", "en", path="/")
            page = inst.page(BASE + "/")
            self.assertIn("No Android app of the game yet: the app is built from it.", page)
            # One main button on the page: the setup's way on (ADM-550).
            self.assertEqual(len(main_buttons(page)), 1)
            # The API says the same: no failure, and no client yet.
            with admin.app.test_request_context():
                _, token = admin.tokens.make("test", "read", ("admin", True, None))
            api = {"Authorization": f"Bearer {token}"}
            facts = inst.client.get("/opendmtq/api/v1/status", headers=api).get_json()
            self.assertIsNone(facts["app"]["build_error"])
            self.assertFalse(facts["app"]["client"])
            # With the client imported the same try says nothing (it was before the client came), and a build that
            # fails after it is the owner's to know, in red with why.
            inst.write("apk/base/client.apk", "PK")
            inst.status(state="failed", error="smali: expected 1 match(es), found 0", time=int(time.time()) + 2)
            page = inst.page(BASE + "/")
            tile = re.search(r'<span class="lbl">App</span><span class="num([^"]*)">', page)
            self.assertEqual(tile.group(1), " badc")
            self.assertTrue(inst.client.get("/opendmtq/api/v1/status", headers=api).get_json()["app"]["client"])

    def test_the_game_servers_strip_starts_once_the_game_files_are_in(self):
        # Red from a new server's first minute, and still red at 50 % after its setup: a server waiting for its files is
        # not a server that does not answer (ADM-501).
        answers = {"now": WAITING}
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: answers["now"]):
            self.assertIsNone(admin.status.game_state())
            answers["now"] = dict(WAITING, ok=True, game_data=True)
            self.assertEqual(admin.status.game_state(), "ok")
            answers["now"] = None
            self.assertEqual(admin.status.game_state(), "bad")
            # A day kept while the files were missing, then an hour of answers: no red, the share counted from the
            # answers alone.
            now = time.time()
            kept = [{"at": int(now - 300 * k), "cpu": 1.0, "peak": 2.0, "wait": 0.0, "mem": 10.0,
                     "game": "ok" if k < 12 else None} for k in range(60)]
            answers["now"] = dict(WAITING, ok=True, game_data=True)
            with mock.patch.dict(admin.status._machine, {"points": collections.deque(kept, maxlen=288), "since": now - 18000}):
                inst.sign_in()
                view = admin.status.machine_view(shutil.disk_usage(inst.root))
            self.assertEqual(view["answered"], 100.0)
            # The strip's own cells (the key under it names every state): the last hour answered, the rest no record.
            cells = re.findall(r'<i class="s-([a-z]+)"', str(view["game_strip"]).split("</div>")[0])
            self.assertEqual(len(cells), 48)
            self.assertNotIn("bad", cells)
            self.assertEqual(cells[-2:], ["ok", "ok"])
            self.assertEqual(set(cells[:-3]), {"none"})

    def test_one_line_for_one_state_on_a_new_servers_pages(self):
        # Two lines saying the same, one yellow and one red: one line per state, and red only for what failed (ADM-502).
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: WAITING):
            inst.sign_in()
            status = inst.page(BASE + "/")
            self.assertIn("The server is not set up yet. Next step: Game files.", status)
            self.assertNotIn("The game cannot start yet", status)
            songs_page = inst.page(BASE + "/songs")
            self.assertEqual(songs_page.count("The game cannot start yet"), 1)
            self.assertNotIn("No client data yet", songs_page)
            self.assertNotIn('class="flash bad"', songs_page)
            # The pages that say nothing of it themselves keep the line above them.
            self.assertIn("The game cannot start yet", inst.page(BASE + "/players"))
        # A game server that does not answer: the page's own line, a step to take, plain.
        with HostInstall() as inst:
            inst.sign_in()
            songs_page = inst.page(BASE + "/songs")
            said = re.search(r'<p class="flash ([a-z]+)" role="status">No client data yet', songs_page)
            self.assertIsNotNone(said, songs_page)
            self.assertEqual(said.group(1), "note")

    def test_the_app_page_waits_for_the_games_android_app(self):
        # Build offered as the page's main button with nothing to build from; the setup's own step waits (ADM-503).
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: WAITING):
            inst.status(state="failed", error="no base APK in data/apk/base; run ./opendmtq import <folder> first")
            inst.sign_in()
            page = inst.page(BASE + "/app")
            self.assertNotIn("no base APK", page)
            self.assertIn("No Android app of the game yet: the app is built from it.", page)
            self.assertIn(f'<a href="{BASE}/setup?step=files">Import it in the first step</a>', page)
            self.assertIn("No app yet.", page)
            self.assertNotIn("Build one for this server", page)
            # This server's build waits for it; another address's is not offered until it is in (ADM-551).
            buttons = re.findall(r'<button class="btn[^"]*" data-again data-label="[^"]*"\s*(disabled)?>', page)
            self.assertEqual(buttons, ["disabled"])
            # In containers the command line brings it: its words, the same wait.
            with mock.patch.object(setup, "HOST_INSTALL", False):
                self.assertIn("import the game's Android app first", inst.page(BASE + "/app"))
            # With the client there, the build is the page's main button again.
            inst.write("apk/base/client.apk", "PK")
            page = inst.page(BASE + "/app")
            self.assertNotIn("No Android app of the game yet", page)
            self.assertRegex(page, r'<button class="btn btn-primary" data-again data-label="[^"]*" >')

    def test_a_lost_signing_key_is_said_in_the_pages_words(self):
        # The builder's advice for a lost key is English, for its log and the command lines: the Status page, the App page
        # and the setup's app step say it in theirs, with the way back (ADM-513).
        advice = ("the signing key data/apk/keystore/opendmtq.jks is missing, but the apps in data/apk/out were signed with "
                  "it, and phones only install an update signed with the same key. Put it back from a backup.")
        # A backup here holds the key (the words where none does: ADM-569).
        with HostInstall() as inst, mock.patch.object(admin.songs, "has_game_data", lambda: True), \
                mock.patch.object(admin.apps, "key_in_a_backup", lambda: True):
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.status(state="failed", error=advice, time=int(time.time()) + 2)
            inst.sign_in()
            inst.client.set_cookie("opendmtq_lang", "ko", path="/")
            for url in (BASE + "/", BASE + "/app", BASE + "/setup?step=app"):
                page = inst.page(url)
                self.assertNotIn("data/apk/keystore", page, url)
                self.assertIn("휴대폰의 앱에 서명한 키가 없습니다. 백업 페이지에서 백업의 더 보기를 누르고 서명 키만 복원을 누르면 "
                              "키가 돌아옵니다", page, url)

    def test_one_card_says_no_plays_until_the_first_play(self):
        # Six cards that each said only that there were no plays yet (ADM-504).
        with HostInstall() as inst:
            with sqlite3.connect(inst.db) as con:
                con.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (7, 'Doyun', '7', 'a')")
            inst.sign_in()
            page = inst.page(BASE + "/")
            self.assertEqual(page.count("No plays yet."), 1)
            self.assertIn('id="plays"', page)
            for title in ("Plays, last 30 days", "Best records by grade", "Recent plays"):
                self.assertNotIn(title, page)
            # The first play: the plays' cards, each with what it draws.
            with sqlite3.connect(inst.db) as con:
                con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) "
                            "VALUES (7, 101, 900000, 'A', 0, 1, ?)", (int(time.time()) - 60,))
                con.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) "
                            "VALUES (101, 7, 900000, 'A', 'N', 'N', 0)")
            page = inst.page(BASE + "/")
            self.assertNotIn('id="plays"', page)
            for title in ("Plays, last 30 days", "Best records by grade", "Recent plays"):
                self.assertIn(title, page)


def main_buttons(page):
    """The buttons and links of a page drawn as its main button (btn-primary among their classes): [(tag, its words)]."""
    return [(tag, re.sub(r"<[^>]+>", "", words).strip())
            for tag, words in re.findall(r'<(a|button) class="btn[^"]*\bbtn-primary\b[^"]*"[^>]*>(.*?)</\1>', page, re.S)]


def tile(page, label):
    """A Status tile's figure and the classes of its figure, by the tile's label: (classes, figure, the line under it)."""
    found = re.search(r'<span class="lbl">' + re.escape(label) + r'</span><span class="num([^"]*)">([^<]*)</span>'
                      r'(?:<span class="tile-meter[^"]*"><span[^>]*></span></span>)?<span class="tile-sub[^"]*">(.*?)</span>', page, re.S)
    return (found.group(1).split(), found.group(2), re.sub(r"<[^>]+>", " ", found.group(3)).strip()) if found else None


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class FirstRunPagesTest(unittest.TestCase):
    """What a new server's own pages and its setup show to someone who opens them for the first time, and what they show
    after a reset (ADM-550 on)."""

    def test_a_new_servers_status_page_has_the_setup_as_its_one_main_button(self):
        # The setup's line said the next step with a plain button while Make an account was the page's amber one; once the
        # setup was done, Make an account and the app's Download were both amber; the Maintenance tile said the server was
        # down while it ran and waited for the game's files; the Backups tile was amber before anything was worth a backup
        # (ADM-550).
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: WAITING):
            inst.sign_in()
            for lang, words, label, waiting, maint, backups in (
                    ("en", "Continue the setup", "Maintenance", "Players can get in once the game files are in", "The server is down", "Backups"),
                    ("ko", "설정 계속하기", "점검", "게임 파일을 가져오면 접속 가능", "서버 꺼짐", "백업")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/")
                self.assertEqual(main_buttons(page), [("a", words)], lang)
                self.assertIn(f'<a class="btn btn-sm btn-primary" href="{BASE}/setup">{words}</a>', page)
                self.assertEqual(tile(page, label)[2], waiting, lang)
                self.assertNotIn(maint, page)
                # Nothing worth a backup yet: the figure plain, not amber.
                self.assertNotIn("warnc", tile(page, backups)[0], lang)
        # A game server that does not answer at all is down.
        with HostInstall() as inst:
            inst.sign_in()
            self.assertEqual(tile(inst.page(BASE + "/"), "Maintenance")[2], "The server is down")
        # The setup done, an app on offer: Make an account the one main button; the app's Download plain; no backup yet now
        # a step to take, in amber.
        done = {s: True for s in setup.STEPS}
        with HostInstall() as inst, mock.patch.object(setup, "steps_done", lambda: done), \
                mock.patch.object(admin.core, "server_health", lambda fresh=False: dict(WAITING, ok=True, game_data=True)):
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.sign_in()
            page = inst.page(BASE + "/")
            self.assertEqual(main_buttons(page), [("a", "Make an account")])
            self.assertIn(f'<a class="btn" href="{BASE}/app/download/OpenDMTQ-x.apk">Download</a>', page)
            self.assertIn("warnc", tile(page, "Backups")[0])
            self.assertEqual(tile(page, "Maintenance")[2], "Players can get in")

    def test_the_app_page_offers_no_build_for_another_address_before_the_client_is_in(self):
        # Its field and its button stood there, the button drawn as one that waits but nothing saying for what, while the
        # page's own build said it waited for the game's Android app; the field's example was English on the Korean page
        # (ADM-551).
        with HostInstall() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: WAITING):
            inst.sign_in()
            for lang, title in (("en", "Build for another address"), ("ko", "다른 주소용 앱")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/app")
                self.assertNotIn(title, page)
                self.assertNotIn('name="host" value=""', page)
            inst.write("apk/base/client.apk", "PK")
            for lang, title, hint in (("en", "Build for another address", "address:port"), ("ko", "다른 주소용 앱", "주소:포트")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/app")
                self.assertIn(title, page)
                self.assertIn(f'placeholder="{hint}"', page)
                self.assertNotIn('placeholder="host:port"', page)
                # Both builds can start now.
                self.assertEqual(re.findall(r'<button class="btn[^"]*" data-again data-label="[^"]*"\s*(disabled)?>', page), ["", ""])

    def test_the_files_step_once_done_has_the_way_on_first_and_none_of_the_servers_own_copies(self):
        # After the import the step went on offering imports, the install's own data/content among them ("/home/player/
        # openDMTQ: client data folder .../data/content"), and Next came last, some 2,200 px down on a phone: the way on is
        # right under the tiles, importing again behind a disclosure of its own, closed until the owner is at it, and the
        # server's own copies are never offered (ADM-555).
        with HostInstall() as inst:
            # A host install in its owner's home, as the one command makes it: its data folder (OPENDMTQ_DATA) holding the
            # client data the import copied there, and the game's files the owner brought, in Downloads.
            own = inst.path("home/openDMTQ/data")
            game_folder(os.path.join(own, "content"))
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            inst.write("home/Downloads/DMTQ/game.apk", "PK")
            game_folder(inst.path("home/Downloads/DMTQ/dmtq"))
            with mock.patch.dict(os.environ, {"OPENDMTQ_DATA": own}):
                setup._scan.update(key=None)
                self.assertEqual([f["path"] for f in setup.found_on_this_pc()], [inst.path("home/Downloads/DMTQ")])
                # Gone through in the picker, the server's own folder is listed and offers nothing to import.
                listed = setup.listing(os.path.join(own, "content"))
                self.assertFalse(listed["importable"])
                self.assertIsNone(listed["tree"])
                inst.write("apk/base/client.apk", "PK")
                inst.sign_in()
                with mock.patch.object(admin.songs, "has_game_data", lambda: True), \
                        mock.patch.object(admin.songs, "missing_game_files", lambda: []), \
                        mock.patch.object(admin.songs, "catalog", lambda: [{}] * 26):
                    page = inst.page(BASE + "/setup?step=files")
                    browsing = inst.page(BASE + "/setup?step=files&dir=" + urllib.parse.quote(inst.path("home/Downloads")))
            self.assertNotIn(own, page)
            nxt = page.index(f'<a class="btn btn-primary" href="{BASE}/setup?step=address">Next</a>')
            again = page.index('<details class="file-forms file-again" id="again"><summary>Import again')
            # The way on first, then the disclosure closed, the found files and the picker inside it.
            self.assertLess(nxt, again)
            self.assertLess(again, page.index('id="found"'))
            self.assertLess(page.index('id="picker"'), page.index("</details>", page.index('id="picker"')))
            self.assertEqual(len(main_buttons(page)), 1)
            # Going through the picker opens it.
            self.assertIn('<details class="file-forms file-again" id="again" open>', browsing)
        # Before the files are in, the import is the step itself: no disclosure, no Next.
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertNotIn("file-again", page)
            self.assertNotIn(">Next</a>", page)

    def test_the_folder_pickers_places_go_by_their_names(self):
        # The places above the picker were raw paths ("/home/player/Desktop", "/") and the way to a folder began "/ › home"
        # (ADM-556): each place by its name, the way from the home folder for a folder in it, the top of the file system
        # named as such.
        with HostInstall() as inst:
            os.makedirs(inst.path("home/Documents"))
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            inst.sign_in()
            for lang, names, way, top in (
                    ("en", ["Home", "Downloads", "Desktop", "Documents", "Top folder"], ["Home", "Downloads", "DMTQ"], "Top folder"),
                    ("ko", ["홈", "다운로드", "바탕 화면", "문서", "최상위 폴더"], ["홈", "다운로드", "DMTQ"], "최상위 폴더")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/setup?step=files&dir=" + urllib.parse.quote(inst.path("home/Downloads/DMTQ")))
                shown = re.search(r'<div class="setup-places"[^>]*>([\s\S]*?)</div>', page).group(1)
                self.assertEqual(re.findall(r'<a class="btn btn-sm" href="[^"]*" title="[^"]*">([^<]*)</a>', shown), names, lang)
                crumbs = re.search(r'<nav class="setup-crumbs"[^>]*>([\s\S]*?)</nav>', page).group(1)
                self.assertEqual([re.sub(r"<[^>]+>", "", c) for c in re.findall(r'<(?:a href="[^"]*"|b aria-current="location")>([^<]*)</', crumbs)],
                                 way, lang)
                # The file system's top, by its name too.
                page = inst.page(BASE + "/setup?step=files&dir=%2F")
                self.assertIn(f'<b aria-current="location">{top}</b>', page)
            # The API keeps the paths, for what reads them.
            with admin.app.test_request_context():
                _, token = admin.tokens.make("test", "read", ("admin", True, None))
            listed = inst.client.get("/opendmtq/api/v1/setup", headers={"Authorization": f"Bearer {token}"}).get_json()
            self.assertIn(inst.path("home/Downloads"), listed["files"]["places"])

    def test_the_setups_last_step_has_the_download_pages_code(self):
        # The Status page had the code a phone scans for the download page, the setup's last step neither it nor the way to
        # that page, though its own module said it would (ADM-559): once the app is ready, both, beside what is ready; the
        # step's main button stays the way to the Status page.
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.write("apk/out/download-qr.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
            inst.sign_in()
            for lang, words, caption in (("en", "Open the download page", "Or scan it to download the app"),
                                         ("ko", "다운로드 페이지 열기", "또는 이 코드를 찍어 앱 다운로드")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/setup?step=app")
                ready = re.search(r'<div class="setup-app invite-in">[\s\S]*?<figure class="invite-qr">[\s\S]*?</figure>', page)
                self.assertIsNotNone(ready, lang)
                self.assertIn(f'<img src="{BASE}/qr.svg"', ready.group(0))
                self.assertIn(caption, ready.group(0))
                self.assertRegex(ready.group(0), r'<a class="btn" href="http://[^"]+/opendmtq/download.php">' + re.escape(words) + "</a>")
            self.assertEqual(inst.client.get(BASE + "/qr.svg").status_code, 200)
            # No code drawn (an app from before the builder drew one): no picture, the way to the page all the same.
            os.remove(inst.path("apk/out/download-qr.svg"))
            page = inst.page(BASE + "/setup?step=app")
            self.assertNotIn("invite-qr", page)
            self.assertIn(">다운로드 페이지 열기</a>", page)

    def test_a_restart_is_said_once_the_server_page_is_back(self):
        # After the Server page's Restart and its wait, nothing said it had happened: only the time the server runs since
        # changed (ADM-560). Back from the wait, once another start answers, the page says it once, at its own address.
        with HostInstall() as inst:
            inst.sign_in()
            with mock.patch.object(admin.lifecycle, "restart_server", lambda: None):
                wait = inst.client.post(BASE + "/server/restart", data={"csrf": inst.csrf()}).get_data(as_text=True)
            back = re.search(r'data-back="([^"]+)"', wait).group(1).replace("&amp;", "&")
            self.assertEqual(back, f"{BASE}/server?restarted={setup.STARTED}")
            # The process that asked is still the one answering (no restart came): nothing said.
            r = inst.client.get(back)
            self.assertEqual((r.status_code, r.headers["Location"]), (302, f"{BASE}/server"))
            self.assertNotIn("has started again", inst.page(f"{BASE}/server"))
            # Another start answers: said once, in the page's words, and not again on a reload.
            with mock.patch.object(setup, "STARTED", "999-1"):
                for lang, words in (("en", "The server has started again."), ("ko", "서버를 다시 시작했습니다.")):
                    inst.client.set_cookie("opendmtq_lang", lang, path="/")
                    page = inst.client.get(back, follow_redirects=True).get_data(as_text=True)
                    self.assertIn(words, page, lang)
                    self.assertNotIn(words, inst.page(f"{BASE}/server"), lang)

    def test_a_failed_builds_why_is_said_as_it_ends(self):
        # A build stopped by a lost signing key showed only "The last app build failed" while its head still said it was
        # building, the reason only after a reload (ADM-561): the job's why is the reason in the page's words as it ends,
        # and the page's head has the words it takes then.
        key = ("the signing key data/apk/keystore/opendmtq.jks is missing, but the apps in data/apk/out were signed with "
               "it, and phones only install an update signed with the same key. Put it back from a backup.")
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.sign_in()
            # A backup on the Backups page holds the key: its More puts it back.
            kept = mock.patch.object(admin.apps, "key_in_a_backup", lambda: True)
            kept.start()
            self.addCleanup(kept.stop)
            for host, says in ((HOST, key), ("10.0.0.5:8080", key), ("10.0.0.5:8080", "smali: expected 1 match(es), found 0")):
                # The builder (or the patcher, for another address) as it stops: its last line, and for this server's
                # address its outcome in build.json, as it writes them.
                script = f"echo building; echo '{says}' >&2; exit 1"
                if host == HOST:
                    inst.status(state="failed", error=says, time=int(time.time()) + 2)
                with mock.patch.object(admin.core, "PYTHON", ["sh", "-c", script, "sh"]):
                    job_id, _ = admin.apps.start_build(host)
                self.assertTrue(admin.jobs._jobs[job_id]["ended"].wait(30))
                inst.client.set_cookie("opendmtq_lang", "ko", path="/")
                answer = inst.client.get(f"{BASE}/jobs/{job_id}").get_json()
                why = answer["why"]
                # ADM-565: the missing key's failure belongs to the signing stage, the stages before it not reached; any
                # other where the job had come to (before: its first stage, unpacking, marked as the one that failed).
                self.assertEqual((answer["stage"], answer["failed_at"]), (0, 2 if says == key else None), host)
                if says == key:
                    # A sentence of its own under the stages: ended with a full stop.
                    self.assertEqual(why, "휴대폰의 앱에 서명한 키가 없습니다. 백업 페이지에서 백업의 더 보기를 누르고 서명 키만 복원을 "
                                          "누르면 키가 돌아옵니다.", host)
                    inst.client.set_cookie("opendmtq_lang", "en", path="/")
                    self.assertTrue(inst.client.get(f"{BASE}/jobs/{job_id}").get_json()["why"].startswith(
                        "The signing key the phones' apps were signed with is missing"), host)
                else:
                    # Another address's reason the pages do not know: the page's own line stays, no English.
                    self.assertIsNone(why)
            # ADM-569: no backup here holds a key: the way an app with a new key comes, never a backup's More (before: "a
            # backup's More puts it back" where no backup held one).
            kept.stop()
            with mock.patch.object(admin.apps, "key_in_a_backup", lambda: False):
                inst.status(state="failed", error=key, time=int(time.time()) + 2)
                with mock.patch.object(admin.core, "PYTHON", ["sh", "-c", f"echo building; echo '{key}' >&2; exit 1", "sh"]):
                    job_id, _ = admin.apps.start_build(HOST)
                self.assertTrue(admin.jobs._jobs[job_id]["ended"].wait(30))
                inst.client.set_cookie("opendmtq_lang", "ko", path="/")
                why = inst.client.get(f"{BASE}/jobs/{job_id}").get_json()["why"]
                self.assertTrue(why.startswith("휴대폰의 앱에 서명한 키가 없고, 그 키가 든 백업도 없습니다."), why)
                self.assertNotIn("더 보기", why)
                inst.client.set_cookie("opendmtq_lang", "en", path="/")
                why = inst.client.get(f"{BASE}/jobs/{job_id}").get_json()["why"]
                self.assertIn("and no backup here holds it", why)
            inst.client.set_cookie("opendmtq_lang", "ko", path="/")
            # A reason the builder words itself keeps its own first letters (a path, a program's name), a sentence's end
            # added; a plain word starts as a sentence does.
            self.assertEqual(admin.apps.as_sentence("data/apk/base holds no game client to build from"),
                             "data/apk/base holds no game client to build from.")
            self.assertEqual(admin.apps.as_sentence("smali: expected 1 match(es), found 0"), "smali: expected 1 match(es), found 0.")
            self.assertEqual(admin.apps.as_sentence("no reason given"), "No reason given.")
            # The page's head takes its words for a failure from the page.
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["bld2"] = {"id": "bld2", "kind": "build", "state": "running", "log": [], "started": 0, "stage": 0,
                                            "host": HOST}
            try:
                for url in (BASE + "/app?job=bld2", BASE + "/setup?step=app&job=bld2"):
                    self.assertIn('<p class="job-head" role="status" data-failed-title="앱을 만들지 못했습니다">', inst.page(url), url)
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("bld2", None)

    def test_an_imports_two_disclosures_have_two_names(self):
        # While the import ran, the tiles' Details and the job's own lines both read "자세히", one above the other, and
        # meant two things (ADM-557): the job's lines are its log, named so.
        with HostInstall() as inst:
            inst.sign_in()
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["imp2"] = {"id": "imp2", "kind": "import", "state": "running", "log": [], "started": 0, "stage": 0}
            try:
                for lang, details, log, stopped in (("en", "Details", "Log", "The files were not imported"),
                                                    ("ko", "자세히", "로그", "파일을 가져오지 못했습니다")):
                    inst.client.set_cookie("opendmtq_lang", lang, path="/")
                    page = inst.page(BASE + "/setup?step=files&job=imp2")
                    self.assertEqual(re.findall(r'<summary>([^<]*)<svg', page), [details, log], lang)
                    # ADM-562: a failed import's head says so, as the app build's does (before: "Importing. The songs
                    # take some minutes." stayed above the red reason).
                    self.assertIn(f'<p class="job-head" role="status" data-failed-title="{stopped}">', page)
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("imp2", None)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class FilesOnThisPcTest(unittest.TestCase):
    """The game's files in the places people keep files, and a folder picker for anywhere else."""

    def test_the_downloads_folder_is_looked_in_and_the_complete_folder_comes_first(self):
        with HostInstall() as inst:
            # An APK alone on the Desktop, and the APK with the client data and the song data in a folder in Downloads.
            inst.write("home/Desktop/technika-q.apk", "PK")
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            inst.write("home/Downloads/DMTQ/game.apk", "PK")
            game_folder(inst.path("home/Downloads/DMTQ/dmtq"))
            # An archive that is nothing of the game's, beside nothing of the game's.
            os.makedirs(inst.path("home/Downloads/holiday"))
            inst.write("home/Downloads/holiday/photos.zip", "PK")
            found = setup.found_on_this_pc()
            self.assertEqual([f["path"] for f in found],
                             [inst.path("home/Downloads/DMTQ"), inst.path("home/Desktop")])
            self.assertEqual(found[0]["tree"], inst.path("home/Downloads/DMTQ/dmtq"))
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("game.apk", page)
            self.assertIn(f'name="path" value="{inst.path("home/Downloads/DMTQ")}"', page)
            self.assertNotIn("photos.zip", page)

    def test_archives_named_like_the_games_are_found_on_their_own(self):
        with HostInstall() as inst:
            inst.write("home/Downloads/dmtq-files.zip", "PK")
            inst.write("home/Downloads/Technika files.rar", "Rar!")
            inst.write("home/Downloads/tax.zip", "PK")
            hit = setup.look_in(inst.path("home/Downloads"))
            self.assertEqual(hit["archives"], ["dmtq-files.zip", "Technika files.rar"])
            self.assertEqual(hit["apks"], [])

    def test_the_forms_people_have_them_in_are_found(self):
        with HostInstall() as inst:
            # A bundle, an archive in parts (by its first part, with how many more), the iPhone app beside them; this
            # project's own app is none of the game's.
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            for name in ("game.xapk", "server-files.7z.001", "server-files.7z.002", "server-files.7z.003", "game.ipa",
                         "OpenDMTQ-192.168.0.10-v2026.11.01.apk"):
                inst.write(f"home/Downloads/DMTQ/{name}", "x")
            hit = setup.look_in(inst.path("home/Downloads/DMTQ"))
            self.assertEqual(hit["apks"], ["game.xapk"])
            self.assertEqual(hit["archives"], ["server-files.7z.001"])
            self.assertEqual(hit["parts"], {"server-files.7z.001": 2})
            self.assertEqual(hit["iphone"], ["game.ipa"])
            seen = setup.listing(inst.path("home/Downloads/DMTQ"))
            self.assertEqual([n for n, _, _ in seen["files"]],
                             ["game.ipa", "game.xapk", "OpenDMTQ-192.168.0.10-v2026.11.01.apk", "server-files.7z.001"])
            self.assertEqual(seen["parts"]["server-files.7z.001"], 2)
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("2 more parts", page)
            self.assertNotIn("server-files.7z.002", page)

    def test_the_iphone_app_alone_is_found_to_be_said_of_no_use(self):
        with HostInstall() as inst:
            inst.write("home/Downloads/TECHNIKA Q.ipa", "x")
            self.assertEqual(setup.look_in(inst.path("home/Downloads"))["iphone"], ["TECHNIKA Q.ipa"])

    def test_the_server_files_in_another_form_are_found(self):
        with HostInstall() as inst:
            # The game host's folder under another name, with no song list beside it.
            www = inst.path("home/Downloads/server/www")
            os.makedirs(os.path.join(www, "patch", "phone_new"))
            os.makedirs(os.path.join(www, "DMQ", "Songs", "7"))
            inst.write("home/Downloads/server/www/DMQ/Songs/7/7.fpk", "m")
            self.assertEqual(setup.game_folder_in(inst.path("home/Downloads/server")), www)

    def test_the_patch_folder_alone_is_found_and_whole_files_beside_it_first(self):
        with HostInstall() as inst:
            # The patch folder copied out by itself: the client data alone, seen from Downloads and from its own folder,
            # and said once, by its own.
            os.makedirs(inst.path("home/Downloads/patch/phone_new/1.003.005/android/table/us"))
            downloads = inst.path("home/Downloads")
            self.assertEqual(setup.game_folder_in(downloads), downloads)
            self.assertEqual([f["tree"] for f in setup.found_on_this_pc()], [inst.path("home/Downloads/patch")])
            # The whole files beside it: they are what an import of Downloads takes, and what is shown.
            www = inst.path("home/Downloads/server/www")
            os.makedirs(os.path.join(www, "patch", "phone_new"))
            os.makedirs(os.path.join(www, "DMQ", "Songs", "7"))
            inst.write("home/Downloads/server/www/DMQ/Songs/7/7.fpk", "m")
            self.assertEqual(setup.game_folder_in(downloads), www)
            # A folder that holds the patch folder is looked into: the whole files may be beside it there.
            stuff = inst.path("home/Documents/stuff")
            os.makedirs(os.path.join(stuff, "patch", "phone_new", "1.003.005", "android", "table"))
            os.makedirs(os.path.join(stuff, "server", importer.HOST, "patch", "phone_new"))
            self.assertEqual(setup.game_folder_in(inst.path("home/Documents")), os.path.join(stuff, "server"))
            # A folder gone since it was found is still told apart from the others, by its own path.
            self.assertEqual(setup.same_files(inst.path("home/gone")), os.path.normpath(inst.path("home/gone")))

    def test_the_game_data_and_the_songs_alone_are_found_and_named(self):
        with HostInstall() as inst:
            # The patch folder copied out, and the songs' folder with their jackets in a folder of their own.
            os.makedirs(inst.path("home/Downloads/DMTQ/game data/patch/phone_new/1.003.005/android/table/us"))
            os.makedirs(inst.path("home/Downloads/DMTQ/songs/DMQ/Songs/1"))
            inst.write("home/Downloads/DMTQ/songs/DMQ/Songs/1/1.fpk", "m")
            inst.write("home/Downloads/DMTQ/game.apk", "PK")
            found = setup.look_in(inst.path("home/Downloads/DMTQ"))
            self.assertEqual((found["tree"], found["tree_kind"], found["songs_tree"]),
                             (inst.path("home/Downloads/DMTQ/game data"), "game", inst.path("home/Downloads/DMTQ/songs")))
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            # Each named in the page's own words and face, its path in the paths' face as a file's name is (ADM-190).
            self.assertIn('<span class="setup-tree">Client data folder: <span class="setup-file">'
                          + inst.path("home/Downloads/DMTQ/game data") + "</span></span>", page)
            self.assertIn('<span class="setup-tree">Song data folder: <span class="setup-file">'
                          + inst.path("home/Downloads/DMTQ/songs") + "</span></span>", page)
            self.assertIn("The song data", page)
            # In the picker, the songs' folder says what it holds.
            self.assertIn("This folder holds the song data.", inst.page(BASE + "/setup?step=files&dir="
                                                                         + inst.path("home/Downloads/DMTQ/songs")))
            self.assertEqual(setup.what_words(setup.what_is(inst.path("home/Downloads/DMTQ/songs"))),
                             "Song data alone: 1 song")

    def test_a_found_folder_is_named_by_what_it_holds_and_offers_its_songs_only_with_some(self):
        # The game host's folder with no songs' folder in it holds the client data alone: named so, as the look at it
        # says, and its row asks nothing about songs; with its songs' folder it is both, and the row asks (ADM-245).
        with HostInstall() as inst:
            game_folder(inst.path("home/Downloads/DMTQ/dmtq"))
            os.makedirs(inst.path(f"home/Documents/full/{importer.HOST}/patch/phone_new"))
            os.makedirs(inst.path(f"home/Documents/full/{importer.HOST}/DMQ/Songs/1"))
            inst.write(f"home/Documents/full/{importer.HOST}/DMQ/Songs/1/1.fpk", "m")
            self.assertEqual(setup.look_in(inst.path("home/Downloads/DMTQ"))["tree_kind"], "game")
            self.assertEqual(setup.look_in(inst.path("home/Documents"))["tree_kind"], "whole")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            rows = re.findall(r'<li>\s*<div class="setup-found-what">(.*?)</form>', page, re.S)
            alone = next(r for r in rows if "home/Downloads/DMTQ" in r)
            both = next(r for r in rows if "home/Documents" in r)
            self.assertIn('<span class="setup-tree">Client data folder: ', alone)
            self.assertNotIn('name="songs" value="yes" checked', alone)
            self.assertIn('<span class="setup-tree">Client data and song data folder: ', both)
            self.assertIn('name="songs" value="yes" checked', both)

    def test_the_search_asks_each_folder_once(self):
        # The setup searches the home folders at each look at the page: each folder costs one question.
        with HostInstall() as inst:
            for i in range(5):
                os.makedirs(inst.path(f"home/Downloads/folder{i}/inside"))
            asked = []
            real = setup.importer.host_folder
            with mock.patch.object(setup.importer, "host_folder", lambda path, *a, **k: asked.append(path) or real(path, *a, **k)):
                setup.listing(inst.path("home/Downloads"))
            self.assertEqual(sorted(set(asked)), sorted(asked))

    def test_each_file_is_said_for_what_it_is(self):
        with HostInstall() as inst:
            inst.write("home/Downloads/client.apk", "PK")
            inst.write("home/Downloads/other.apk", "PK")
            inst.write("home/Downloads/game.ipa", "x")
            inst.write("home/Downloads/files.7z.002", "x")
            inst.write("home/Downloads/broken.zip", "not an archive")
            www = inst.path("home/Downloads/server/www")
            os.makedirs(os.path.join(www, "patch", "phone_new"))
            for song in ("1", "2"):
                os.makedirs(os.path.join(www, "DMQ", "Songs", song))
                inst.write(f"home/Downloads/server/www/DMQ/Songs/{song}/{song}.fpk", "m")
            inst.sign_in()

            def said(rel):
                r = inst.client.get(BASE + "/setup/what", query_string={"path": inst.path(rel)})
                return r.get_json()
            self.assertEqual(said("home/Downloads/client.apk"), {"ok": True, "text": "Android app 1.3.4, original: ready"})
            self.assertEqual(said("home/Downloads/other.apk"), {"ok": False, "text": "Another app, not the game"})
            self.assertFalse(said("home/Downloads/game.ipa")["ok"])
            self.assertIn("iPhone app", said("home/Downloads/game.ipa")["text"])
            self.assertIn("first part", said("home/Downloads/files.7z.002")["text"])
            self.assertEqual(said("home/Downloads/server/www"), {"ok": True, "text": "Client data and song data, 2 songs"})
            self.assertEqual(said("home/Downloads/gone.apk"), {"ok": False, "text": "Not there any more"})
            with mock.patch.object(setup.importer, "archive_paths", lambda path, say=True: []):
                self.assertIn("Cannot be read", said("home/Downloads/broken.zip")["text"])

    def test_client_data_without_song_data_is_said_as_what_the_folder_holds(self):
        # What the folder holds, nothing of what the game will have: the server may have songs already, which the step's
        # counts above it show (ADM-190).
        with HostInstall() as inst:
            # The client data with the songs' folder beside it, holding none of them.
            www = inst.path("home/Downloads/nosongs/www")
            os.makedirs(os.path.join(www, "patch", "phone_new"))
            os.makedirs(os.path.join(www, "DMQ"))
            inst.sign_in()
            said = inst.client.get(BASE + "/setup/what", query_string={"path": www}).get_json()
            self.assertEqual(said, {"ok": True, "text": "Client data alone: no song data"})

    def test_a_client_changed_for_another_server_is_said_with_its_server(self):
        with HostInstall() as inst:
            inst.sign_in()
            changed = {"kind": "other server", "version": "1.3.5", "hosts": ["play.example.net"], "known": True}
            for name, info, words in (
                    ("changed.apk", changed, "Android app 1.3.5, changed for another server (play.example.net): pointed at this one"),
                    # A version the screen fixes were not made for says so.
                    ("older.apk", {**changed, "version": "1.3.2", "known": False},
                     "Android app 1.3.2, changed for another server (play.example.net): pointed at this one. "
                     "A few screen fixes are made for 1.3.5 and 1.3.4 only.")):
                # A file each: the page keeps what it said of a path for a while.
                inst.write(f"home/Downloads/{name}", "PK")
                with mock.patch.object(setup.importer, "inspect", lambda path: info):
                    text = inst.client.get(BASE + "/setup/what", query_string={"path": inst.path(f"home/Downloads/{name}")}).get_json()
                self.assertEqual(text, {"ok": True, "text": words})

    def test_the_client_in_place_is_said_for_what_it_is(self):
        with HostInstall() as inst:
            inst.sign_in()
            inst.write("apk/base/client.apk", "PK")
            self.assertIn("Android app 1.3.4, original: ready", inst.page(BASE + "/setup?step=files"))
            # Only APKs that are no client: named, with what to do.
            os.remove(inst.path("apk/base/client.apk"))
            inst.write("apk/base/friend.apk", "PK")
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("The app cannot be built from friend.apk", page)
            self.assertFalse(setup.steps_done()["files"])

    def test_the_two_kinds_of_file_are_explained(self):
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("The game's Android app", page)
            self.assertIn(".xapk", page)
            self.assertIn("patch/phone_new", page)

    def test_the_three_files_are_tiles_with_their_forms_behind_details(self):
        # Three boxes of the forms' words up front, then a row of lamps naming the same three again (ADM-507): one tile
        # each, its mark, its name, its state by a lamp and one sentence; the forms behind Details, closed.
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            tiles = re.findall(r'<article class="set-tile file-tile" id="have-([a-z]+)"[\s\S]*?</article>', page)
            self.assertEqual(tiles, ["app", "data", "songs"])
            for key, lamp, sentence in (("app", "wait", "The app for players is made from it."),
                                        ("data", "wait", "The game needs it to start."),
                                        ("songs", "off", "The songs to play, their music and charts.")):
                tile = re.search(rf'<article class="set-tile file-tile" id="have-{key}"[\s\S]*?</article>', page).group(0)
                self.assertIn('<svg class="ico"', tile)
                self.assertIn(f'<span class="lamp {lamp}"></span><span>not yet</span>', tile)
                self.assertIn(f'<p class="tile-sum">{sentence}</p>', tile)
            # The forms each comes in only behind Details, which starts closed.
            more = re.search(r'<details class="file-forms">[\s\S]*?</details>', page).group(0)
            for words in (".xapk", "patch/phone_new", "DMQ folder"):
                self.assertIn(words, more)
                self.assertEqual(page.count(words), more.count(words), words)
            self.assertNotIn('<details class="file-forms" open', page)
            self.assertNotIn("setup-need", page)
            self.assertNotIn("setup-have", page)
            # What came in, each tile by its lamp.
            inst.write("apk/base/client.apk", "PK")
            with mock.patch.object(admin.songs, "has_game_data", lambda: True), \
                    mock.patch.object(admin.songs, "missing_game_files", lambda: []), \
                    mock.patch.object(admin.songs, "catalog", lambda: [{}] * 26):
                page = inst.page(BASE + "/setup?step=files")
            for key, words in (("app", "Android app 1.3.4, original: ready"), ("data", "in place"), ("songs", "26 songs")):
                tile = re.search(rf'<article class="set-tile file-tile" id="have-{key}"[\s\S]*?</article>', page).group(0)
                self.assertRegex(tile, r'<span class="lamp on"></span><span>' + re.escape(words))

    def test_a_folder_the_import_would_not_take_offers_no_import(self):
        # "Import from this folder" under a folder said to have nothing in it, and in the home folder, which the import
        # refuses as too wide (ADM-508).
        with HostInstall() as inst:
            inst.sign_in()
            os.makedirs(inst.path("home/Downloads/empty"))
            os.makedirs(inst.path("home/Downloads/games/DMTQ"))
            for where, offered in (("home", False), ("home/Downloads/empty", False), ("home/Downloads/games", True)):
                page = inst.page(BASE + "/setup?step=files&dir=" + urllib.parse.quote(inst.path(where)))
                self.assertEqual("Import from this folder" in page, offered, where)
            # A path that is not there: the picker opens the nearest folder above it, here the home folder: no import.
            page = inst.page(BASE + "/setup?step=files&dir=" + urllib.parse.quote(inst.path("home/nowhere")))
            self.assertIn("Nothing is at", page)
            self.assertNotIn("Import from this folder", page)

    def test_a_path_is_taken_as_people_paste_it(self):
        home = os.path.expanduser("~")
        with mock.patch.dict(os.environ, {"DMTQ_TEST_HOME": "/home/x"}):
            self.assertEqual(setup.clean_path('  "/home/x/Downloads/DMTQ"  '), "/home/x/Downloads/DMTQ")
            self.assertEqual(setup.clean_path("'/home/x/a b/'"), "/home/x/a b")
            # The name of a setting stays as it is written, never its value: a path from no top, from the home folder.
            for typed in ("$DMTQ_TEST_HOME/Downloads", "${DMTQ_TEST_HOME}/Downloads", "%DMTQ_TEST_HOME%/Downloads"):
                self.assertEqual(setup.clean_path(typed), os.path.join(home, typed.split("/")[0], "Downloads"), typed)
            self.assertEqual(setup.clean_path('""'), "")
            self.assertEqual(setup.clean_path("   "), "")
            # A browser's address for a file, its spaces written as %20.
            self.assertEqual(setup.clean_path("file:///home/x/my%20files/DMTQ"), "/home/x/my files/DMTQ")
        self.assertEqual(setup.clean_path("~/Downloads"), os.path.join(home, "Downloads"))
        self.assertEqual(setup.clean_path("~"), home)
        # From no top: from the home folder, not from wherever the server program runs.
        self.assertEqual(setup.clean_path("Downloads/DMTQ"), os.path.join(home, "Downloads", "DMTQ"))
        # Windows' own forms, as its paths work.
        with mock.patch("os.path", ntpath), mock.patch.object(setup.os, "name", "nt"), \
                mock.patch.dict(os.environ, {"USERPROFILE": "C:\\Users\\me"}):
            self.assertEqual(setup.clean_path('"C:\\Users\\me\\Downloads\\"'), "C:\\Users\\me\\Downloads")
            self.assertEqual(setup.clean_path("D:"), "D:\\")
            self.assertEqual(setup.clean_path("Downloads\\DMTQ"), "C:\\Users\\me\\Downloads\\DMTQ")
            self.assertEqual(setup.clean_path("~\\Downloads"), "C:\\Users\\me\\Downloads")
            self.assertEqual(setup.clean_path("file:///C:/Users/me/My%20Files"), "C:\\Users\\me\\My Files")
            # %USERPROFILE% stays as it is written too, as any other.
            self.assertEqual(setup.clean_path("%USERPROFILE%\\Downloads"), "C:\\Users\\me\\%USERPROFILE%\\Downloads")

    def test_a_path_on_another_computer_is_refused_on_every_system(self):
        # A look at a network share makes Windows sign in there with this PC's own credentials.
        for typed in ("\\\\nas\\share\\DMTQ", "//nas/share/DMTQ", "\\\\?\\UNC\\nas\\share", "file://nas/share/DMTQ", "'\\\\nas\\share'"):
            with self.assertRaises(setup.Refused, msg=typed) as caught:
                setup.clean_path(typed)
            self.assertEqual((caught.exception.status, caught.exception.code), (400, "network_path"))
            with mock.patch("os.path", ntpath), mock.patch.object(setup.os, "name", "nt"):
                with self.assertRaises(setup.Refused, msg=typed):
                    setup.clean_path(typed)
        # This PC's own file:// addresses stay.
        self.assertEqual(setup.clean_path("file://localhost/home/x"), "/home/x")
        # Windows' own forms that reach a share by rules of their own, and a path from the top of no named drive: on
        # Windows only a drive letter's path is taken (a link to the setup could otherwise send the PC to sign in there).
        with mock.patch("os.path", ntpath), mock.patch.object(setup.os, "name", "nt"), \
                mock.patch.dict(os.environ, {"USERPROFILE": "C:\\Users\\me"}):
            for typed in ("\\??\\UNC\\nas\\share", "/??/UNC/nas/share", "\\??\\UNC\\nas\\share\\..\\..\\..",
                          "file:///%3F%3F/UNC/nas/share", "\\Device\\Mup\\nas\\share", "\\Users\\me"):
                with self.assertRaises(setup.Refused, msg=typed) as caught:
                    setup.clean_path(typed)
                self.assertEqual((caught.exception.status, caught.exception.code), (400, "network_path"), typed)
            # A drive letter's, in any of the ways it is written, still opens.
            self.assertEqual(setup.clean_path("c:/Users/me/../me/Downloads"), "c:\\Users\\me\\Downloads")
            self.assertEqual(setup.clean_path("D:"), "D:\\")

    def test_the_picker_says_why_it_will_not_open_a_network_path(self):
        with HostInstall() as inst:
            # The home's Downloads, where the picker opens (HostInstall makes it).
            os.makedirs(inst.path("home/Downloads"), exist_ok=True)
            inst.sign_in()
            with mock.patch.object(setup.os, "scandir", wraps=setup.os.scandir) as looked:
                page = inst.page(BASE + "/setup?step=files&dir=" + urllib.parse.quote("\\\\nas\\share"))
            self.assertIn("Only folders on the server PC open here. Find the folder below.", page)
            # Never looked at; the picker opens where it opens by default.
            self.assertFalse([c for c in looked.call_args_list if "nas" in str(c)])
            self.assertIn('aria-current="location">Downloads</b>', page)
            answer = inst.client.get(BASE + "/setup/what?path=" + urllib.parse.quote("//nas/share/game.apk")).get_json()
            self.assertEqual(answer, {"ok": False, "text": "Only folders on the server PC open here. Find the folder below."})

    def test_a_whole_drive_or_the_home_is_too_wide_to_import(self):
        with HostInstall() as inst:
            self.assertTrue(setup.too_wide("/"))
            self.assertTrue(setup.too_wide(inst.path("home")))
            self.assertFalse(setup.too_wide(inst.path("home/Downloads")))
            inst.sign_in()
            r = inst.client.post(BASE + "/setup/import", data={"csrf": inst.csrf(), "path": inst.path("home"), "songs": "yes"})
            self.assertEqual(r.status_code, 302)
            self.assertIn("whole drive or home folder", inst.page(r.headers["Location"]))
            # No import started (a job another test left in the table stays: not this one's to count).
            self.assertEqual([j for j in admin.jobs._jobs.values() if j["kind"] == "import"], [])

    def test_a_folder_that_cannot_be_read_is_said_before_any_import(self):
        with HostInstall() as inst:
            inst.sign_in()
            with mock.patch.object(setup.os, "access", lambda path, mode: False):
                r = inst.client.post(BASE + "/setup/import", data={"csrf": inst.csrf(), "path": inst.path("home/Downloads")})
            self.assertIn("cannot be read by this program", inst.page(r.headers["Location"]))

    def test_the_picker_is_open_from_the_start_at_downloads_with_the_way_there(self):
        with HostInstall() as inst:
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn('class="setup-crumbs"', page)
            self.assertIn('aria-current="location">Downloads</b>', page)
            self.assertIn(">DMTQ</a>", page)
            # The field holds where the picker is, to change or copy.
            self.assertIn(f'name="dir" value="{inst.path("home/Downloads")}"', page)

    def test_a_typed_file_opens_its_folder_with_the_file_marked(self):
        with HostInstall() as inst:
            os.makedirs(inst.path("home/Downloads/DMTQ"))
            inst.write("home/Downloads/DMTQ/game.apk", "PK")
            inst.sign_in()
            page = inst.page(BASE + "/setup", query_string={"step": "files", "dir": f'"{inst.path("home/Downloads/DMTQ/game.apk")}"'})
            self.assertIn('class="file picked" id="picked"', page)
            self.assertIn('aria-current="location">DMTQ</b>', page)

    def test_a_path_no_system_has_is_taken_without_an_error(self):
        with HostInstall() as inst:
            inst.sign_in()
            # A NUL, as only a made-up address carries one: the page comes, as do the import's and the look's answers.
            r = inst.client.get(BASE + "/setup", query_string={"step": "files", "dir": "/home\0/x"})
            self.assertEqual(r.status_code, 200)
            r = inst.client.post(BASE + "/setup/import", data={"csrf": inst.csrf(), "path": "\0"})
            self.assertEqual(r.status_code, 302)
            # No import started (a job another test left in the table stays: not this one's to count).
            self.assertEqual([j for j in admin.jobs._jobs.values() if j["kind"] == "import"], [])
            answer = inst.client.get(BASE + "/setup/what", query_string={"path": "\0"}).get_json()
            self.assertFalse(answer["ok"])

    def test_a_path_with_nothing_there_says_so(self):
        with HostInstall() as inst:
            inst.sign_in()
            gone = inst.path("home/Downloads/nowhere/deeper")
            page = inst.page(BASE + "/setup", query_string={"step": "files", "dir": gone})
            self.assertIn(f"Nothing is at {gone}", page)
            # The picker opens at the nearest folder above it that is there.
            self.assertIn('aria-current="location">Downloads</b>', page)

    def test_a_file_the_import_cannot_look_at_still_gets_an_answer(self):
        with HostInstall() as inst:
            inst.write("home/Downloads/odd.zip", "x")
            inst.sign_in()
            with mock.patch.object(setup.importer, "what_is", side_effect=FileNotFoundError("7zz")):
                answer = inst.client.get(BASE + "/setup/what", query_string={"path": inst.path("home/Downloads/odd.zip")}).get_json()
            self.assertEqual(answer, {"ok": False, "text": "Could not be checked"})

    @unittest.skipIf(os.name == "nt", "a name of any bytes is a Linux file system's")
    def test_a_name_no_page_can_show_is_left_out_and_the_page_still_comes(self):
        with HostInstall() as inst:
            folder = inst.path("home/Downloads")
            with open(os.path.join(os.fsencode(folder), b"game-\xff.zip"), "wb") as f:
                f.write(b"PK")
            inst.write("home/Downloads/game.apk", "PK")
            inst.sign_in()
            r = inst.client.get(BASE + "/setup", query_string={"step": "files", "dir": folder})
            self.assertEqual(r.status_code, 200)
            self.assertIn("game.apk", r.get_data(as_text=True))

    def test_this_projects_own_download_is_not_taken_for_the_games_files(self):
        with HostInstall() as inst:
            inst.write("home/Downloads/OpenDMTQ-windows.zip", "PK")
            self.assertIsNone(setup.look_in(inst.path("home/Downloads")))

    def test_the_picker_lists_folders_and_the_games_files_and_hides_the_rest(self):
        with HostInstall() as inst:
            top = inst.path("home/Downloads")
            os.makedirs(os.path.join(top, "Music"))
            os.makedirs(os.path.join(top, ".cache"))
            inst.write("home/Downloads/game.apk", "PK" * 600)
            inst.write("home/Downloads/notes.txt", "x")
            seen = setup.listing(top)
            self.assertEqual([n for n, _ in seen["folders"]], ["Music"])
            self.assertEqual([(n, size) for n, size, _ in seen["files"]], [("game.apk", 1200)])
            self.assertEqual(seen["parent"], inst.path("home"))
            self.assertIsNone(setup.listing(inst.path("home/nowhere")))
            # The root has no folder above it.
            self.assertIsNone(setup.listing("/")["parent"])
            inst.sign_in()
            page = inst.page(BASE + f"/setup?step=files&dir={top}")
            self.assertIn("1 KB", page)
            self.assertIn("Up one folder", page)
            self.assertNotIn("notes.txt", page)
            self.assertNotIn(".cache", page)

    def test_the_picker_says_when_a_folder_holds_the_song_files(self):
        with HostInstall() as inst:
            tree = game_folder(inst.path("home/Downloads/dmtq"))
            inst.sign_in()
            # The game host's folder without its songs' folder: the client data alone, as the look at it says (ADM-245).
            self.assertIn("This folder holds the client data.", inst.page(BASE + f"/setup?step=files&dir={tree}"))
            # With it: both.
            os.makedirs(os.path.join(tree, importer.HOST, "DMQ", "Songs", "1"))
            inst.write(f"home/Downloads/dmtq/{importer.HOST}/DMQ/Songs/1/1.fpk", "m")
            self.assertIn("This folder holds the client data and the song data.",
                          inst.page(BASE + f"/setup?step=files&dir={tree}"))
            self.assertEqual(setup.game_folder_in(inst.path("home/Downloads")), tree)

    def test_a_folder_that_cannot_be_opened_says_so_with_the_way_up(self):
        with HostInstall() as inst:
            inst.sign_in()
            locked = inst.path("home/Downloads/locked")
            os.makedirs(locked)
            # A folder there that this program may not read; the picker opens the folder above it.
            real = setup.listing
            with mock.patch.object(setup, "listing", side_effect=lambda path: None if path == locked else real(path)):
                page = inst.page(BASE + "/setup", query_string={"step": "files", "dir": locked})
            self.assertIn("cannot be opened: there is no permission for it", page)
            self.assertIn("Up one folder", page)

    def test_the_top_of_a_drive_has_no_way_up(self):
        self.assertIsNone(setup.parent_of("/"))
        self.assertEqual(setup.parent_of("/home/"), "/")
        # As Windows' paths work: "C:" alone would be the program's own folder on that drive.
        with mock.patch("os.path", ntpath):
            self.assertIsNone(setup.parent_of("C:\\"))
            self.assertEqual(setup.parent_of("C:\\Users"), "C:\\")
            self.assertIsNone(setup.parent_of("\\\\nas\\share\\"))

    def test_each_folder_is_looked_in_once(self):
        with HostInstall() as inst, mock.patch.object(setup, "look_in", wraps=setup.look_in) as looked:
            os.makedirs(inst.path("home/Documents"))
            setup.found_on_this_pc()
            folders = [c.args[0] for c in looked.call_args_list]
            # Downloads is a place of its own and a folder of the home.
            self.assertEqual(len(folders), len(set(folders)))
            self.assertIn(inst.path("home/Downloads"), folders)

    def test_the_look_through_the_usual_places_is_kept_a_little_while(self):
        with HostInstall() as inst, mock.patch.object(setup, "look_in", wraps=setup.look_in) as looked:
            setup.found_on_this_pc()
            count = looked.call_count
            setup.found_on_this_pc()
            self.assertEqual(looked.call_count, count)
            # Older than that: looked at again.
            with mock.patch.object(setup, "SCAN_LIFE", 0):
                setup.found_on_this_pc()
            self.assertGreater(looked.call_count, count)

    def test_more_files_than_are_listed_is_said_too(self):
        with HostInstall() as inst, mock.patch.object(setup, "MAX_LISTED", 2):
            for n in range(3):
                inst.write(f"home/Downloads/{n}.zip", "PK")
            self.assertTrue(setup.listing(inst.path("home/Downloads"))["more"])

    def test_songs_without_the_game_data_are_listed_with_the_warning(self):
        # Imported on their own before the client data: there, and the page says what is missing.
        song = {"song_id": 7, "name": "seven", "full_name": "Seven Seas", "artist_name": "Someone", "song_patterns": []}
        with HostInstall() as inst, mock.patch.object(admin.songs, "has_game_data", lambda: False), \
                mock.patch.object(admin.songs, "base_song_list", lambda: [song]):
            inst.sign_in()
            page = inst.page(BASE + "/songs")
            self.assertIn("No client data yet", page)
            self.assertIn("Seven Seas", page)

    def test_the_songs_page_leads_to_the_import_on_this_pc(self):
        with HostInstall() as inst, mock.patch.object(admin.songs, "has_game_data", lambda: True), \
                mock.patch.object(admin.songs, "base_song_list", lambda: []):
            inst.sign_in()
            page = inst.page(BASE + "/songs")
            self.assertIn("Import yours from a folder on the server PC", page)
            self.assertIn(f'href="{BASE}/setup?step=files#found">Choose the folder</a>', page)
        # In a container the command line does it, as the page says.
        with HostInstall(host_install=False) as inst, mock.patch.object(admin.songs, "has_game_data", lambda: True), \
                mock.patch.object(admin.songs, "base_song_list", lambda: []):
            inst.sign_in()
            page = inst.page(BASE + "/songs")
            self.assertIn("./opendmtq import --songs", page)
            self.assertNotIn("Choose the folder", page)

    def test_on_kubernetes_the_pages_name_the_charts_way(self):
        with HostInstall(host_install=False) as inst, mock.patch.object(setup, "IN_KUBERNETES", True):
            inst.sign_in()
            self.assertIn("runs on Kubernetes", inst.page(BASE + "/setup?step=files"))
            address = inst.page(BASE + "/setup?step=address")
            self.assertIn("helm upgrade", address)
            self.assertNotIn("./opendmtq host", address)

    def test_in_a_container_the_page_names_the_command_instead(self):
        with HostInstall(host_install=False) as inst:
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=files")
            self.assertIn("./opendmtq import --songs", page)
            self.assertNotIn("Found on this PC", page)
            self.assertEqual(inst.client.post(BASE + "/setup/import", data={"csrf": inst.csrf(), "path": "/"}).status_code, 404)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class ImportTest(unittest.TestCase):
    """The import: the importer and the song list, as a job the page follows."""

    def run_import(self, inst, path, **form):
        started = {}

        def start_job(kind, cmd, env=None, **details):
            started.update(kind=kind, cmd=cmd, env=env, details=details)
            return "job1"

        with mock.patch.object(admin.jobs, "start_job", start_job):
            r = inst.client.post(BASE + "/setup/import", data={"csrf": inst.csrf(), "path": path, **form})
        return r, started

    def test_a_folder_is_imported_with_the_songs_and_the_list_is_made_after(self):
        with HostInstall() as inst:
            inst.sign_in()
            folder = inst.path("home/Downloads")
            r, job = self.run_import(inst, folder, songs="yes")
            self.assertEqual(r.status_code, 302)
            self.assertIn("job=job1", r.headers["Location"])
            self.assertEqual(job["kind"], "import")
            self.assertEqual([c[-1] for c in job["cmd"]], ["opendmtq_tools.importer", "opendmtq_tools.songs"])
            self.assertEqual(job["env"]["OPENDMTQ_IMPORT_IN"], folder)
            self.assertEqual((job["env"]["IMPORT_GAME"], job["env"]["IMPORT_SONGS"]), ("yes", "yes"))
            self.assertNotIn("IMPORT_ONLY", job["env"])

    def test_the_songs_alone_come_in_whatever_the_box(self):
        # A folder of the songs alone has nothing else to import: the box has no say there, and is not shown.
        with HostInstall() as inst:
            inst.sign_in()
            os.makedirs(inst.path("home/Downloads/songs/DMQ/Songs/1"))
            inst.write("home/Downloads/songs/DMQ/Songs/1/1.fpk", "m")
            r, job = self.run_import(inst, inst.path("home/Downloads/songs"))
            self.assertEqual(job["env"]["IMPORT_SONGS"], "yes")
            page = inst.page(BASE + "/setup?step=files&dir=" + inst.path("home/Downloads/songs"))
            # The import buttons plain: the step's one primary button is its way on.
            self.assertRegex(page, r'<input type="hidden" name="songs" value="yes">\s*<button class="btn" data-again >'
                                   r'Import from this folder')
            self.assertNotIn("Import the songs too", page)

    def test_a_failed_import_says_why_in_the_pages_language(self):
        with HostInstall() as inst:
            inst.sign_in()
            cases = [(["base APK: none found (need ...)", "game files: none found (looked for ...)"], "Neither the game's Android app"),
                     (["game files: none found (looked for ...)"], "No client data or song data there"),
                     (["  skip x.rar: 7-Zip could not unpack it (exit 2); an archive in parts needs ..."], "An archive could not be opened"),
                     (["import error: cannot read /in as uid 1000; make it readable"], "This program cannot read that folder"),
                     # SRV-332: a full disk, in the words every page has for it (before: no why, "the lines above say why").
                     (["base APK: x.apk (original)", "import error: [Errno 28] No space left on device: "
                       "'/srv/data/apk/base/client.apk.part'"], "The disk is full."),
                     # ADM-570: a folder this server's user may not write, by its path (before: no reason but the log).
                     (["import error: [Errno 13] Permission denied: '/srv/data/content/DMQ'"],
                      "Access to /srv/data/content/DMQ is denied."),
                     (["import error: [Errno 13] Permission denied: '/srv/data/content.new/web' -> '/srv/data/content/web'"],
                      "Access to /srv/data/content/web is denied."),
                     (["songs: s has no song list, and the server has no client data to make one from: import the client data first, then the songs"], "The songs need the client data on the server first"),
                     (["something else"], None)]
            for lines, words in cases:
                with self.subTest(words=words):
                    admin.jobs._jobs["failed1"] = {"id": "failed1", "kind": "import", "state": "failed", "log": lines,
                                                   "started": 0, "explain": setup.import_failure}
                    why = inst.client.get(BASE + "/jobs/failed1").get_json()["why"]
                    self.assertTrue(why.startswith(words) if words else why is None, why)
            # In Korean on a Korean page.
            inst.client.get(BASE + "/lang?to=ko&next=" + BASE + "/")
            admin.jobs._jobs["failed1"]["log"] = ["game files: none found (looked for ...)"]
            self.assertIn("클라이언트 데이터도 곡 데이터도 없습니다", inst.client.get(BASE + "/jobs/failed1").get_json()["why"])
            admin.jobs._jobs.pop("failed1")

    def test_an_app_file_has_no_songs_box(self):
        with HostInstall() as inst:
            inst.sign_in()
            inst.write("home/Downloads/game.apk", "PK")
            page = inst.page(BASE + "/setup?step=files&dir=" + inst.path("home/Downloads"))
            row = page[page.index("game.apk <span"):]
            row = row[:row.index("</li>")]
            self.assertNotIn("Import the songs too", row)

    def test_a_single_file_is_its_folder_with_only_that_file(self):
        with HostInstall() as inst:
            inst.sign_in()
            inst.write("home/Downloads/client.apk", "PK")
            _, job = self.run_import(inst, inst.path("home/Downloads/client.apk"))
            self.assertEqual(job["env"]["OPENDMTQ_IMPORT_IN"], inst.path("home/Downloads"))
            self.assertEqual(job["env"]["IMPORT_ONLY"], "client.apk")
            # The box unticked: no songs.
            self.assertEqual(job["env"]["IMPORT_SONGS"], "no")

    def test_a_path_that_is_gone_or_a_second_import_is_refused(self):
        with HostInstall() as inst:
            inst.sign_in()
            r, job = self.run_import(inst, inst.path("home/gone"))
            self.assertEqual(job, {})
            self.assertIn("That folder or file is not there any more.", inst.page(r.headers["Location"]))
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["busy"] = {"id": "busy", "kind": "import", "state": "running", "log": [], "started": 0}
            try:
                r, job = self.run_import(inst, inst.path("home/Downloads"))
                self.assertEqual(job, {})
                self.assertIn("An import is running already", inst.page(r.headers["Location"]))
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("busy", None)

    def test_the_page_follows_a_running_import(self):
        with HostInstall() as inst:
            inst.write("home/Desktop/client.apk", "PK")
            inst.sign_in()
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["imp"] = {"id": "imp", "kind": "import", "state": "running", "log": [], "started": 0}
            try:
                page = inst.page(BASE + "/setup?step=files&job=imp")
                self.assertIn("Importing. The songs take some minutes.", page)
                # admin.js follows it from the log box: where to ask, and the step again when it is done or gone.
                self.assertIn(f'data-job="{BASE}/jobs/imp" data-done="{BASE}/setup?step=files" data-gone="{BASE}/setup?step=files"', page)
                # Its import buttons wait for it.
                self.assertRegex(page, r'data-again\s+disabled')
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("imp", None)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class JobStagesTest(unittest.TestCase):
    """The setup's import and an app's build followed by their stages, in the page's words, with the tools' own lines
    behind Details (ADM-506). Before: the raw English log on the Korean page, the only thing that moved."""

    # The importer's and the song list's lines as they print them (a setup's import of a folder of stand-in files).
    IMPORT = ["base APK: client.apk (client 1.3.4, original)", "client data and songs: folder /home/player/Downloads/DMTQ/dmtq",
              "  client data and 0 songs, 0 charts (26 other files) -> data/content",
              "song list: 26 songs, 25 small jackets made for the site"]
    # The builder's and the patcher's (the setup's build of the app for this address).
    BUILD = ["builder: building (forced)", "base     client.apk (client 1.3.4, original)", "server   http://192.168.1.10:8791/",
             "patching", "  metadata  ->  192.168.1.10:8791", "naming   TECHNIKA Q (192.168.1.10:8791)", "target   Android API 28",
             "rebuilding and signing", "adding   arm32 runtime v0.12.0 for phones without 32-bit support",
             "done     data/apk/out/opendmtq-phone-app-2026.12.01-android-192.168.1.10-8791.apk"]

    def test_each_stage_comes_with_its_own_line(self):
        for kind, lines, stages in (("import", self.IMPORT, [0, 1, 2, 2]), ("build", self.BUILD, [0, 0, 0, 1, 1, 1, 1, 2, 2, 2])):
            job = {"kind": kind, "stage": 0}
            seen = []
            for line in lines:
                admin.jobs.advance(job, line)
                seen.append(job["stage"])
            self.assertEqual(seen, stages, kind)
            # Never back: a later line of an earlier stage's kind leaves it where it is.
            admin.jobs.advance(job, lines[1])
            self.assertEqual(job["stage"], 2)
        # A job of another kind has none.
        other = {"kind": "backup"}
        admin.jobs.advance(other, "patching")
        self.assertNotIn("stage", other)

    def test_a_jobs_stage_is_said_to_the_page_and_kept_in_its_row(self):
        with HostInstall() as inst:
            inst.sign_in()
            printed = "; ".join(f"print({line!r})" for line in self.IMPORT[:2])
            job_id = admin.jobs.start_job("import", [admin.core.PYTHON[0], "-c", printed])
            for _ in range(100):
                if admin.jobs.get(job_id)["state"] != "running":
                    break
                time.sleep(0.05)
            said = inst.client.get(f"{BASE}/jobs/{job_id}", headers={"X-Requested-With": "fetch"}).get_json()
            self.assertEqual(said["stage"], 1)
            # Another replica reads it from the row, whatever lines the row kept.
            self.assertEqual(admin.jobs._look(job_id)["stage"], 1)
            # And the API's job says it.
            with admin.app.test_request_context():
                _, token = admin.tokens.make("test", "read", ("admin", True, None))
            api = inst.client.get(f"/opendmtq/api/v1/jobs/{job_id}", headers={"Authorization": f"Bearer {token}"}).get_json()
            self.assertEqual(api["job"]["stage"], 1)

    def test_the_waits_say_the_stages_in_words_and_keep_the_log_behind_details(self):
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.sign_in()
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["imp"] = {"id": "imp", "kind": "import", "state": "running", "log": [], "started": 0, "stage": 0}
                admin.jobs._jobs["bld"] = {"id": "bld", "kind": "build", "state": "running", "log": [], "started": 0, "stage": 0,
                                           "host": HOST}
            try:
                for url, words in ((BASE + "/setup?step=files&job=imp", ("게임의 안드로이드 앱 가져오기", "클라이언트 데이터와 곡 데이터 복사하기", "곡 목록 만들기")),
                                   (BASE + "/setup?step=app&job=bld", ("게임의 안드로이드 앱 풀기", "이 서버 주소로 고치기", "다시 묶고 서명하기")),
                                   (BASE + "/app?job=bld", ("게임의 안드로이드 앱 풀기", "이 서버 주소로 고치기", "다시 묶고 서명하기"))):
                    inst.client.set_cookie("opendmtq_lang", "ko", path="/")
                    page = inst.page(url)
                    wait = re.search(r'<div class="job-wait"[\s\S]*?</details>', page)
                    self.assertIsNotNone(wait, url)
                    # Its stages in the page's words, the first under way.
                    self.assertEqual(re.findall(r'<li data-stage="\d"[^>]*><span class="mark" aria-hidden="true"></span><span>([^<]*)</span>', wait.group(0)),
                                     list(words), url)
                    self.assertIn('<li data-stage="0" class="is-now">', wait.group(0))
                    # The tools' own lines behind Details, closed: the log box inside it, and none outside.
                    # Named its log, apart from the page's Details (ADM-557).
                    self.assertRegex(wait.group(0), r'<details class="job-log"><summary>로그[\s\S]*<pre class="log" id="log" data-job=')
                    self.assertEqual(page.count('<pre class="log"'), 1, url)
                    self.assertNotIn('<details class="job-log" open', page)
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("imp", None)
                    admin.jobs._jobs.pop("bld", None)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AddressTest(unittest.TestCase):
    """The address phones use: one of this PC's own, written to .env, then a restart the host program does."""

    def choose(self, inst, host):
        return inst.client.post(BASE + "/setup/address", data={"csrf": inst.csrf(), "host": host})

    def test_another_address_of_this_pc_is_saved_and_the_server_asked_to_start_again(self):
        with HostInstall() as inst, mock.patch.object(setup, "this_pcs_addresses", lambda: [HOST, "10.0.0.5"]):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn('<option value="10.0.0.5">10.0.0.5</option>', page)
            r = self.choose(inst, "10.0.0.5")
            self.assertEqual(r.status_code, 200)
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "# The owner's own note stays.\nPUBLIC_HOST=10.0.0.5\nADMIN_PASSWORD=pw\n")
            self.assertTrue(os.path.exists(inst.path("run/restart.request")))
            # The page waits for the new process, then signs in again with a new key, at the players' step.
            body = r.get_data(as_text=True)
            with open(inst.path("run/signin.token"), encoding="ascii") as f:
                key = f.read()
            self.assertIn(f'data-instance="{setup.STARTED}" data-back="{BASE}/setup/start?key={key}&amp;step=players"', body)

    def test_the_setups_restarts_wait_in_the_server_pages_part(self):
        # The setup's restart wait had no lamp and nothing that moved for a minute, beside the Server page's (ADM-511): one
        # part for all of them, a turning mark by the bold words, the lead, the line for a slow start.
        part = re.compile(r'<section class="card" id="restart-wait" data-ping="[^"]+" data-instance="[^"]+" data-back="[^"]+">\s*'
                          r'<p class="auto-line big" role="status"><span class="turn" aria-hidden="true"></span><b>([^<]+)</b></p>\s*'
                          r'<p class="lead">[^<]+</p>\s*<p class="meta" id="slow" hidden>[^<]+</p>\s*</section>')
        with HostInstall() as inst, mock.patch.object(setup, "this_pcs_addresses", lambda: [HOST, "10.0.0.5"]):
            inst.sign_in()
            waits = {"address": self.choose(inst, "10.0.0.5").get_data(as_text=True),
                     "database": inst.page(BASE + "/setup/database/restarting")}
            with mock.patch.object(admin.lifecycle, "restart_server", lambda: None):
                waits["server"] = inst.client.post(BASE + "/server/restart", data={"csrf": inst.csrf()}).get_data(as_text=True)
            titles = {}
            for name, page in waits.items():
                found = part.search(page)
                self.assertIsNotNone(found, name)
                titles[name] = found.group(1)
            self.assertEqual(titles["server"], "The server is restarting")
            self.assertEqual(titles["address"], "Starting again with the new address")

    def test_nothing_else_starts_while_an_import_runs(self):
        running = {"j": {"id": "j", "kind": "import", "state": "running", "log": [], "started": time.time()}}
        with HostInstall() as inst, mock.patch.object(setup, "this_pcs_addresses", lambda: [HOST, "10.0.0.5"]):
            inst.sign_in()
            inst.write("apk/base/client.apk", "PK")
            csrf = inst.csrf()
            with mock.patch.dict(admin.jobs._jobs, running):
                # A restart now would cut the import off.
                r = inst.client.post(BASE + "/setup/address", data={"csrf": csrf, "host": "10.0.0.5"})
                self.assertIn("An import is running", inst.page(r.headers["Location"]))
                self.assertFalse(os.path.exists(inst.path("run/restart.request")))
                with open(inst.path(".env"), encoding="utf-8") as f:
                    self.assertIn(f"PUBLIC_HOST={HOST}\n", f.read())
                # The import may be bringing the client in: the build waits too.
                with mock.patch.object(admin.jobs, "start_job", side_effect=AssertionError("started")):
                    r = inst.client.post(BASE + "/setup/build", data={"csrf": csrf})
                    self.assertIn("An import is running", inst.page(r.headers["Location"]))

    def test_with_sign_in_services_the_way_back_names_their_new_redirect_addresses(self):
        with HostInstall() as inst, mock.patch.object(setup, "this_pcs_addresses", lambda: [HOST, "10.0.0.5"]):
            with setup.core.db() as con:
                put_provider(con, "a", "Keycloak", key="keycloak", preset="keycloak", issuer="https://id.example.com/realms/main", client_id="x")
            inst.sign_in()
            body = self.choose(inst, "10.0.0.5").get_data(as_text=True)
            back = html.unescape(re.search(r'data-back="([^"]+)"', body).group(1))
            self.assertIn("step=players&moved=1", back)
            # The server started again for the new address, and the browser comes back: the players' step says it.
            with mock.patch.object(setup.core, "PUBLIC_HOST", "10.0.0.5"):
                page = inst.client.get(back, follow_redirects=True).get_data(as_text=True)
                self.assertIn("once the new one is registered there: Keycloak: <code>http://10.0.0.5/opendmtq/sso/callback/keycloak</code>.", page)
                self.assertNotIn("redirect address", inst.page(BASE + "/setup?step=players"))

    def test_the_address_in_use_already_needs_no_restart(self):
        with HostInstall() as inst:
            inst.sign_in()
            r = self.choose(inst, HOST)
            self.assertEqual(r.status_code, 302)
            self.assertIn("step=players", r.headers["Location"])
            self.assertFalse(os.path.exists(inst.path("run/restart.request")))

    def test_from_another_pc_the_restart_leads_back_through_the_sign_in(self):
        with HostInstall() as inst:
            inst.sign_in()
            csrf = inst.csrf()
            r = inst.client.post(BASE + "/setup/address", data={"csrf": csrf, "host": "10.0.0.5"},
                                 environ_base={"REMOTE_ADDR": "192.168.0.20"})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(os.path.exists(inst.path("run/restart.request")))
            # No one-time link: it would not open from there.
            self.assertFalse(os.path.exists(inst.path("run/signin.token")))
            self.assertNotIn("/setup/start", r.get_data(as_text=True))

    def test_no_address_found_says_what_to_do(self):
        with HostInstall() as inst, mock.patch.object(setup, "this_pcs_addresses", lambda: []):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn("No network address found", page)
            self.assertNotIn("only address", page)

    def test_the_port_stays_as_it_was(self):
        with HostInstall() as inst, mock.patch.object(admin.core, "PUBLIC_HOST", f"{HOST}:8790"):
            inst.sign_in()
            self.choose(inst, "10.0.0.5")
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertIn("PUBLIC_HOST=10.0.0.5:8790\n", f.read())

    def test_an_address_phones_cannot_reach_is_refused(self):
        with HostInstall() as inst:
            inst.sign_in()
            for host in ("127.0.0.1", "169.254.3.4", "8.8.8.8", "my-pc", ""):
                r = self.choose(inst, host)
                self.assertEqual(r.status_code, 302, host)
                self.assertIn("is not an address on the server PC", inst.page(r.headers["Location"]), host)
            self.assertFalse(os.path.exists(inst.path("run/restart.request")))
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertIn(f"PUBLIC_HOST={HOST}\n", f.read())

    def test_in_a_container_the_address_is_the_command_lines(self):
        with HostInstall(host_install=False) as inst:
            inst.sign_in()
            self.assertIn("./opendmtq host &lt;address&gt;", inst.page(BASE + "/setup?step=address"))
            # ADM-566: on a Korean page the commands' placeholders are Korean, as the Server page's are (before: the
            # address step's <address> beside the Server page's <이름>).
            inst.client.set_cookie("opendmtq_lang", "ko", path="/")
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn("./opendmtq host &lt;주소&gt;", page)
            self.assertIn("./opendmtq db move &lt;주소&gt;", page)
            self.assertNotIn("&lt;address&gt;", page)
            inst.client.set_cookie("opendmtq_lang", "en", path="/")
            self.assertEqual(self.choose(inst, "10.0.0.5").status_code, 404)

    def test_a_command_to_run_has_its_copy_button_and_the_lines_before_one_mark(self):
        # On Docker Compose the address step's and the files step's commands were bare boxes with no Copy, and the lines
        # before the address's command and the database's ended one in "." and one in ":" (ADM-510).
        with HostInstall(host_install=False) as inst:
            inst.sign_in()
            for step, command in (("address", "./opendmtq host &lt;address&gt;"), ("files", "./opendmtq import --songs &lt;folder&gt;")):
                page = inst.page(BASE + f"/setup?step={step}")
                self.assertRegex(page, r'<div class="setup-cmd"><div class="copy-box"><code class="line">' + re.escape(command)
                                 + r'</code><button type="button" class="btn btn-sm" data-copy ')
            inst.client.set_cookie("opendmtq_lang", "ko", path="/")
            page = inst.page(BASE + "/setup?step=address")
            # Before a command's box, or before the database's ways, each named with its command (a list of its own).
            lines = re.findall(r'<p class="meta">([^<]*(?:<[^/][^>]*>[^<]*</[^>]+>[^<]*)*)</p>\s*'
                               r'(?:<div class="setup-cmd">|<pre class="log">|<ul class="setup-db-ways">)', page)
            self.assertEqual(len(lines), 2, lines)
            self.assertEqual({line.strip()[-1] for line in lines}, {":"}, lines)

    def test_only_private_addresses_of_this_pc_are_offered(self):
        class Probe:
            def __init__(self, *a):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def connect(self, where):
                pass

            def getsockname(self):
                return ("192.168.0.10", 50000)

        infos = [(2, 1, 6, "", (a, 0)) for a in ("127.0.1.1", "192.168.0.10", "169.254.1.1", "10.0.0.5", "8.8.8.8")]
        with mock.patch.object(setup.socket, "socket", Probe), mock.patch.object(setup.socket, "getaddrinfo", lambda *a: infos), \
                mock.patch.object(setup, "interface_addresses", lambda: []):
            self.assertEqual(setup.this_pcs_addresses(), ["192.168.0.10", "10.0.0.5"])

    def test_with_no_way_out_the_computers_interfaces_still_say(self):
        # No default route, and its name on 127.0.1.1, as usual on Debian and Ubuntu: the page used to say it found no address.
        listed = ("2: eth0    inet 192.168.0.10/24 scope global eth0\n"
                  "3: docker0    inet 172.17.0.1/16 scope global docker0\n"
                  "4: vboxnet0    inet 192.168.56.1/24 scope global vboxnet0\n")
        with mock.patch.object(setup.socket, "socket", side_effect=OSError("no route")), \
                mock.patch.object(setup.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.1.1", 0))]), \
                mock.patch.object(setup.subprocess, "run", return_value=mock.Mock(stdout=listed)):
            self.assertEqual(setup.this_pcs_addresses(), ["192.168.0.10"])

    def test_the_settings_file_keeps_its_other_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env")
            with open(path, "w", encoding="utf-8") as f:
                f.write("A=1\n# note\nPUBLIC_HOST=old\n")
            with mock.patch.object(setup, "ENV_FILE", path):
                setup.save_env({"PUBLIC_HOST": "10.0.0.5", "NEW": "x"})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "A=1\n# note\nPUBLIC_HOST=10.0.0.5\nNEW=x\n")

    def test_the_settings_file_as_notepad_saves_it(self):
        # A byte order mark in front of the first key, Windows line ends, spaces around "=": the address is changed in
        # place, never written a second time beside the old one (DEP-43).
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("\ufeffPUBLIC_HOST = old\r\nADMIN_PASSWORD=x\r\n")
            with mock.patch.object(setup, "ENV_FILE", path):
                setup.save_env({"PUBLIC_HOST": "10.0.0.5"})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "PUBLIC_HOST=10.0.0.5\nADMIN_PASSWORD=x\n")

    @unittest.skipUnless(hasattr(os, "fchmod"), "a system with file modes")
    def test_the_settings_and_the_one_time_sign_in_are_the_owners_alone(self):
        # .env holds the passwords, the one-time sign-in opens these pages: other users of the PC must not read them.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env")
            with open(path, "w", encoding="utf-8") as f:
                f.write("ADMIN_PASSWORD=x\n")
            # Written by an earlier version, readable by everyone; a sibling left from a write cut off, too.
            os.chmod(path, 0o644)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write("half")
            os.chmod(path + ".tmp", 0o644)
            with mock.patch.object(setup, "ENV_FILE", path), mock.patch.object(setup, "SIGNIN_FILE", os.path.join(tmp, "signin.token")):
                setup.save_env({"PUBLIC_HOST": "10.0.0.5"})
                key = setup.new_signin_key()
            for name in (".env", "signin.token"):
                self.assertEqual(os.stat(os.path.join(tmp, name)).st_mode & 0o777, 0o600, name)
            with open(os.path.join(tmp, "signin.token"), encoding="ascii") as f:
                self.assertEqual(f.read(), key)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DatabaseChoiceTest(unittest.TestCase):
    """ADM-411: the address step says where the server keeps its data, one line under the address, with a quiet link that
    opens another database's fields there (the Database group's Move form's): no step more for whoever keeps the file.
    Tested and used as the Database group does it (its Test, its Move: a new server's database is prepared and the
    server starts again on it), the move followed on the step, then the restart's wait; elsewhere the commands that do
    it."""

    # The Database group as these pages may change it here (a host install's own .env), and as they may not.
    HERE = {"here": True, "network": False, "by_words": "", "commands": [], "current": {"kind": "sqlite"},
            "tls_choices": [("prefer", "When the server offers it"), ("on", "Always")]}
    THERE = {"here": False, "network": False, "by_words": "This server's database is set in .env. To move it, run on the server PC:",
             "commands": ["./opendmtq db move <address>", "./opendmtq db set <address>"], "tls_choices": []}

    def group(self, view, landed=()):
        """The Database group's look stood in for: its view, and the words of a move that ended."""
        return mock.patch.multiple(admin.database_card, view=lambda: view, landing=lambda: list(landed))

    def test_the_file_and_a_quiet_link_to_another_database_add_no_step(self):
        with HostInstall() as inst, self.group(self.HERE):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn('<p class="meta">The data is in a file on the server PC. <a href="#setup-db-sheet" role="button" '
                          'data-sheet="setup-db-sheet" aria-haspopup="dialog">Use another database</a></p>', page)
            # The move's steps in a sheet the words open (the Settings card's, settings_macros.html), sent to the Database
            # group's Test and Move; the old panel's classes are gone (before: the fields all at once in a panel).
            self.assertIn('<dialog class="sheet" id="setup-db-sheet"', page)
            panel = page[page.index('id="setup-db-form"'):]
            panel = panel[:panel.index("</form>")]
            for old in ("set-panel", "set-fields", "set-pair", "pem-row", "pem-pick", "data-kinds"):
                self.assertNotIn(old, page)
            self.assertEqual(re.findall(r'<li data-for="(\w+)">', page[page.index('id="setup-db-sheet"'):]),
                             ["kind", "where", "certs", "check", "there", "go"])
            # The kinds a new server moves to: the network ones (it keeps its file already).
            self.assertEqual(re.findall(r'name="kind" value="(\w+)"', panel), ["mysql", "pgsql"])
            for field in ('name="kind"', 'name="host"', 'name="port"', 'name="name"', 'name="user"', 'name="password"', 'name="tls"',
                          'name="ca_path"', 'name="cert_file"', 'name="key_password"', 'name="url"', 'name="replace"'):
                self.assertIn(field, panel)
            self.assertIn(f'action="{BASE}/setup/database/move"', panel)
            self.assertIn(f'formaction="{BASE}/setup/database/test" formnovalidate data-inplace data-run name="step" value="check"', panel)
            # Laid out as the Database group's move: the address and its port side by side, the encryption's default
            # marked and chosen.
            self.assertIn('<div class="field-pair"><div class="field grow"><label for="setup-db-host">', panel)
            self.assertIn(f'value="prefer" checked data-fact="{admin.strings.STRINGS["en"]["db.tls_prefer"]}"><span>'
                          f'{admin.strings.STRINGS["en"]["db.tls_pill_prefer"]} <small>{admin.strings.STRINGS["en"]["set.src_default"]}</small>',
                          panel)
            self.assertIn('<div class="go-inline"><button class="btn btn-primary">Use this database</button></div>', panel)
            # No step more: the same four, and the step's Next goes on to the players.
            self.assertEqual(setup.STEPS, ("files", "address", "players", "app"))
            self.assertIn(f'href="{BASE}/setup?step=players">Next', page)
            inst.client.get(BASE + "/lang?to=ko&next=" + BASE + "/")
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn("데이터는 서버 PC의 파일에 있습니다.", page)
            self.assertIn("다른 데이터베이스 쓰기", page)

    def test_a_test_says_what_came_of_it_on_the_step(self):
        tested = []

        def test(target, move=False):
            tested.append((target.dialect, target.host, target.port, target.name, target.user, move))
            return {"ok": True, "words": "MariaDB 11.8 answered in 3 ms.", "has_data": True, "dialect": "mariadb"}

        with HostInstall() as inst, self.group(self.HERE), mock.patch.object(admin.database_card, "test", test):
            inst.sign_in()
            r = inst.client.post(BASE + "/setup/database/test", data={"csrf": inst.csrf(), "kind": "mysql", "host": "192.168.1.20",
                                                                     "port": "3306", "name": "opendmtq", "user": "opendmtq",
                                                                     "password": "made-up"})
            self.assertEqual(r.headers["Location"], f"{BASE}/setup?step=address#setup-db-sheet")
            # A move's check (the database in use refused there).
            self.assertEqual(tested, [("mysql", "192.168.1.20", 3306, "opendmtq", "opendmtq", True)])
            page = inst.page(r.headers["Location"])
            self.assertIn("MariaDB 11.8 answered in 3 ms.", page)
            # Another server's data there: what the move would do with it.
            self.assertIn(admin.strings.STRINGS["en"]["db.move_replace"], page)

    def test_use_moves_followed_on_the_step_then_the_restarts_wait(self):
        started = []

        def start_move(form, files):
            started.append(form.get("url"))
            return "move1"

        job = {"move1": {"id": "move1", "kind": "db-move", "state": "running", "log": ["Testing the new database"], "started": time.time()}}
        with HostInstall() as inst, self.group(self.HERE), mock.patch.object(admin.database_card, "start_move", start_move):
            inst.sign_in()
            r = inst.client.post(BASE + "/setup/database/move", data={"csrf": inst.csrf(), "url": "postgres://opendmtq@192.168.1.20/opendmtq"})
            self.assertEqual(r.headers["Location"], f"{BASE}/setup?step=address&job=move1")
            self.assertEqual(started, ["postgres://opendmtq@192.168.1.20/opendmtq"])
            with mock.patch.dict(admin.jobs._jobs, job):
                page = inst.page(r.headers["Location"])
            # Its stages under the Settings card's words for a move.
            self.assertIn('<h3 class="step-title">Moving the data to another database</h3>', page)
            self.assertIn(f'data-done="{BASE}/setup/database/restarting?instance={setup.STARTED}"', page)
            # Followed in the sheet, which opens at the move's stages (its words say so: See the move).
            self.assertIn('<dialog class="sheet" id="setup-db-sheet" aria-labelledby="setup-db-sheet-title" data-open-at="moving">', page)
            self.assertIn('data-sheet="setup-db-sheet" aria-haspopup="dialog">See the move</a>', page)
            self.assertIn('<ol class="moving" data-stages>', page)
            # The restart's wait: this process seen replaced, then the step again, signed in by a one-time key.
            body = inst.page(f"{BASE}/setup/database/restarting?instance={setup.STARTED}")
            with open(inst.path("run/signin.token"), encoding="ascii") as f:
                key = f.read()
            self.assertIn(f'data-instance="{setup.STARTED}" data-back="{BASE}/setup/start?key={key}&amp;step=address"', body)

    def test_the_data_there_is_asked_on_its_own_page_and_the_last_page_says_what_it_does(self):
        # ADM-536: another server's data where the move goes is asked about on a page of its own (shown where the check
        # found some, admin.js: data-if-data), before the last; the last page's lines follow the choice (plain, replaced:
        # its backup first, used as it is); the move's stages in words with no count before it comes, its log behind
        # Details (before: Use or Replace under What happens, whose lines stayed the same whatever was chosen; the log open
        # under the stages, "Copying … rows").
        fresh = dict(self.HERE, fresh=True)
        with HostInstall() as inst, self.group(fresh):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            form = page[page.index('id="setup-db-form"'):]
            form = form[:form.index("</form>")]
            there = re.search(r'<fieldset class="step" data-page="there" data-path="move" data-if-data>[\s\S]*?</fieldset>', form)
            self.assertIsNotNone(there)
            self.assertEqual(re.findall(r'name="there" value="(\w+)"', there.group(0)), ["use", "replace"])
            go = re.search(r'<fieldset class="step" data-page="go"[\s\S]*?</fieldset>', form).group(0)
            self.assertNotIn('name="there"', go)
            lines = dict((mode, re.findall(rf'<li data-happens="{mode}"[^>]*>([^<]*)</li>', go)) for mode in ("plain", "replace", "use"))
            en = admin.strings.STRINGS["en"]
            self.assertEqual(lines, {"plain": [en["setup.db_lead"]], "replace": [en["db.go_backup"], en["setup.db_lead"]],
                                     "use": [en["db.go_use"]]})
            # The certificates offered on the check's page only after a check that stopped at them.
            self.assertIn('data-add="certs" data-certs-only hidden>', form)
        job = {"move1": {"id": "move1", "kind": "db-move", "state": "running", "log": ["Testing the new database"],
                         "started": time.time(), "stages": ["db.step_test", "db.step_check", "db.step_prepare", "db.step_copy",
                                                            "db.step_compare", "db.step_switch"]}}
        with HostInstall() as inst, self.group(fresh), mock.patch.dict(admin.jobs._jobs, job):
            inst.sign_in()
            for lang, copying in (("en", "Copying the data"), ("ko", "데이터를 복사합니다")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/setup?step=address&job=move1")
                stages = re.search(r'<ol class="moving" data-stages>[\s\S]*?</ol>', page).group(0)
                self.assertIn(f"<span>{copying}</span>", stages)
                self.assertNotIn("…", stages)
                self.assertRegex(page, r'</ol>\s*<details class="job-log"><summary>[^<]+<svg[\s\S]*?</summary>\s*<pre class="log" id="log"')
                self.assertNotIn('<details class="job-log" open', page)

    def test_a_move_to_the_database_in_use_is_refused_at_its_check(self):
        # ADM-537: the database the server keeps its data in now, picked in the move's sheet (its card tagged in use; the
        # file page's default, which is shown): its check stops, why said, before any Move (before: it passed, the last
        # page promised a copy onto itself, and only Move's red band said the data was there already).
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/server")
            self.assertIn(f'name="file" autocomplete="off" spellcheck="false" value="{admin.core.DB}"', page)
            r = inst.client.post(BASE + "/server/settings/db/test", data={"csrf": inst.csrf(), "which": "move", "step": "check",
                                                                          "kind": "sqlite", "file": admin.core.DB})
            page = inst.page(r.headers["Location"])
            region = re.search(r'<div class="check-wrap" id="db-move-check"[\s\S]*?</div>', page).group(0)
            self.assertIn('data-ok="0"', region)
            # Said on the item of what the database holds; the one before it not checked, as nothing was (before: ticked
            # as passed, with a kind and version no connection had found, "SQLite" with none, "MySQL" for MariaDB).
            self.assertRegex(region, r'<li class="c-skip"><span class="mark" aria-hidden="true"></span><span class="what">Version</span></li>')
            self.assertNotIn('class="c-ok"', region)
            self.assertRegex(region, r'<li class="c-bad"><span class="mark" aria-hidden="true"></span><span class="what">Can keep '
                                     r"this server(?:'|&#39;)s data</span><span class=\"note\">" + re.escape(html.escape(
                                         admin.strings.STRINGS["en"]["db.why_same"])))

    def test_the_moves_restart_wait_says_what_restarts(self):
        # ADM-489: after a move the wait names the new database, in both languages (before: "Starting again with the new
        # address" / "새 주소로 다시 켜는 중", the address step's own wait).
        with HostInstall() as inst, self.group(self.HERE):
            inst.sign_in()
            for lang, title, other in (("en", "Starting again on the new database", "Starting again with the new address"),
                                       ("ko", "새 데이터베이스로 다시 켜는 중", "새 주소로 다시 켜는 중")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                body = inst.page(f"{BASE}/setup/database/restarting?instance={setup.STARTED}")
                # The restart's wait, the one part every restart shows: what happens in bold by its turning mark.
                self.assertIn(f"<b>{title}</b>", body)
                self.assertNotIn(other, body)

    def test_an_address_that_names_nothing_is_said_in_the_pages_words(self):
        # ADM-490: a Test or a Use with nothing typed, or a whole address the server cannot use, without the sheet's own
        # checks (no scripts, an older page, the API): why in the page's words, in both languages, never DATABASE_URL
        # (before: "DATABASE_URL names no address of the database server", in English on the Korean page too).
        with HostInstall() as inst, self.group(self.HERE):
            inst.sign_in()
            for lang, empty, scheme in (
                    ("en", "no address of the database server is given",
                     "the whole address starts with none of mysql://, mariadb://, postgres:// and sqlite:"),
                    ("ko", "데이터베이스 서버의 주소가 없습니다",
                     "전체 주소가 mysql://, mariadb://, postgres://, sqlite: 중 어느 것으로도 시작하지 않습니다")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                for path in ("/setup/database/test", "/setup/database/move"):
                    page = inst.client.post(BASE + path, follow_redirects=True, data={
                        "csrf": inst.csrf(), "kind": "mysql", "host": "", "port": "3306", "name": "opendmtq",
                        "user": "opendmtq"}).get_data(as_text=True)
                    self.assertIn(empty, page, (lang, path))
                    self.assertNotIn("DATABASE_URL", page)
                page = inst.client.post(BASE + "/setup/database/test", follow_redirects=True, data={
                    "csrf": inst.csrf(), "url": "oracle://opendmtq@192.168.1.20/opendmtq", "step": "check"}).get_data(as_text=True)
                region = re.search(r'<div class="check-wrap" id="setup-db-check".*?</div>', page, re.S).group(0)
                self.assertIn(scheme, region)
                self.assertNotIn("DATABASE_URL", region)

    def test_a_move_refused_is_said_on_the_step(self):
        def start_move(form, files):
            raise admin.core.Refused(409, "db_unreachable", "The move did not start: nothing answers at 192.168.1.20.")

        with HostInstall() as inst, self.group(self.HERE), mock.patch.object(admin.database_card, "start_move", start_move):
            inst.sign_in()
            r = inst.client.post(BASE + "/setup/database/move", data={"csrf": inst.csrf(), "kind": "mysql", "host": "192.168.1.20"})
            self.assertEqual(r.headers["Location"], f"{BASE}/setup?step=address#setup-db-sheet")
            self.assertIn("nothing answers at 192.168.1.20", inst.page(r.headers["Location"]))

    def test_a_check_asked_by_the_sheets_step_comes_back_as_its_list(self):
        # The sheet's check step (step=check): nothing said at the foot of the screen, the step's list drawn once on the
        # next look, item by item (before: a sentence at the foot of the screen, the fields all at once).
        def test(target, move=False):
            return {"ok": False, "why": "refused", "detail": "", "dialect": "mysql"}

        with HostInstall() as inst, self.group(self.HERE), mock.patch.object(admin.database_card, "test", test):
            inst.sign_in()
            page = inst.client.post(BASE + "/setup/database/test", follow_redirects=True, data={
                "csrf": inst.csrf(), "kind": "mysql", "host": "192.0.2.20", "port": "3306", "name": "opendmtq",
                "user": "opendmtq", "step": "check"}).get_data(as_text=True)
            # Nothing flashed (the setup's own lines may wear the flash's look: an address step with no address found).
            self.assertNotIn("data-said", page)
            region = re.search(r'<div class="check-wrap" id="setup-db-check".*?</div>', page, re.S).group(0)
            self.assertIn('data-ok="0"', region)
            self.assertEqual(re.findall(r'<li class="c-(\w+)">', region), ["bad", "skip", "skip", "skip", "skip"])
            self.assertIn("nothing answers at 192.0.2.20:3306", region)

    def test_where_the_pages_do_not_keep_it_the_commands_do(self):
        # ADM-491: on Docker Compose each command named by what it is for, Compose's own MariaDB and PostgreSQL beside the
        # server among them, each to copy (before: db move and db set one under the other, nothing saying which, and no
        # db use).
        with HostInstall(host_install=False) as inst, self.group(self.THERE), \
                mock.patch.object(admin.settings, "install_kind", lambda: "docker"):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn("The data is in a file on the server PC.</p>", page)
            # No sheet to open here: the commands do it (behind their disclosure, ADM-558).
            self.assertNotIn('data-sheet="setup-db-sheet"', page)
            self.assertNotIn('id="setup-db-sheet"', page)
            self.assertIn("This server&#39;s database is set in .env.", page)
            ways = page[page.index('<ul class="setup-db-ways">'):]
            ways = ways[:ways.index("</ul>")]
            self.assertEqual(re.findall(r"<li><span>([^<]+)</span>.*?<code class=\"line\">([^<]+)</code>", ways),
                             [("A database server you run", "./opendmtq db move &lt;address&gt;"),
                              ("MariaDB beside OpenDMTQ, on the server PC", "./opendmtq db use mariadb"),
                              ("PostgreSQL beside OpenDMTQ, on the server PC", "./opendmtq db use postgres")])
            self.assertEqual(ways.count("data-copy"), 3)
            self.assertNotIn("db set", page)

    def test_on_docker_compose_the_database_commands_wait_behind_one_line(self):
        # The address step stacked four command boxes on Docker Compose, the address's and three of the database's, while
        # the host install has one quiet link (ADM-558): one sentence of where the data is, and the three commands behind
        # a disclosure of that link's words, closed.
        with HostInstall(host_install=False) as inst, self.group(self.THERE), \
                mock.patch.object(admin.settings, "install_kind", lambda: "docker"):
            inst.sign_in()
            for lang, words in (("en", "Use another database"), ("ko", "다른 데이터베이스 쓰기")):
                inst.client.set_cookie("opendmtq_lang", lang, path="/")
                page = inst.page(BASE + "/setup?step=address")
                other = re.search(r'<details class="file-forms setup-db-other"><summary>([^<]*)<svg[\s\S]*?</details>', page)
                self.assertIsNotNone(other, lang)
                self.assertEqual(other.group(1), words)
                # The database's three commands inside it; outside it, the address's one box alone.
                self.assertEqual(other.group(0).count('<div class="copy-box">'), 3)
                self.assertEqual(page.replace(other.group(0), "").count('<div class="copy-box">'), 1)

    def test_after_a_move_the_step_says_where_the_data_is_now(self):
        # The move's words once (the Database group's landing), and the database named as its tile names it, with its
        # own name (ADM-538; before, by its address: "mariadb://opendmtq@192.168.1.20:3306/opendmtq").
        from opendmtq_tools.data import settings as data_settings
        landed = ["The server now keeps its data in the MariaDB database opendmtq on 192.168.1.20."]
        moved = dict(self.HERE, network=True)
        there = data_settings.parse("mariadb://opendmtq@192.168.1.20:3306/opendmtq")
        with HostInstall() as inst, self.group(moved, landed), mock.patch.object(admin.core, "database_settings", lambda: there):
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=address")
            self.assertIn(landed[0], page)
            self.assertIn("The data is in the MariaDB database opendmtq on 192.168.1.20. <a", page)
            self.assertNotIn("mariadb://", page[page.index('id="setup-db"'):page.index('id="setup-db"') + 600])
            inst.client.set_cookie("opendmtq_lang", "ko", path="/")
            self.assertIn("데이터는 192.168.1.20의 MariaDB 데이터베이스 opendmtq에 있습니다.", inst.page(BASE + "/setup?step=address"))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class StopTest(unittest.TestCase):
    """Stopping the server from the admin pages (the Server page; until 0.11.0 the foot of Maintenance)."""

    def test_on_this_pc_the_page_asks_the_program_to_stop_and_says_how_to_start_again(self):
        with HostInstall() as inst:
            inst.sign_in()
            page = inst.page(BASE + "/server")
            self.assertIn("Stop the server", page)
            self.assertIn('data-ask="', page)
            r = inst.client.post(BASE + "/server/stop", data={"csrf": inst.csrf()})
            self.assertEqual(r.status_code, 200)
            # Here, not Windows: the command starts it again (the Wine test reads the Windows words).
            self.assertIn("./opendmtq start", r.get_data(as_text=True).replace("<wbr>", ""))
            self.assertNotIn("OpenDMTQ.exe", r.get_data(as_text=True))
            self.assertTrue(os.path.isfile(inst.path("run/stop.request")))

    def test_a_stop_that_cannot_be_asked_says_why_and_what_to_do(self):
        with HostInstall() as inst:
            inst.sign_in()
            # The run folder gone from under the pages: the request cannot be written.
            with mock.patch.object(setup, "RUN_DIR", inst.path("gone/run")):
                r = inst.client.post(BASE + "/server/stop", data={"csrf": inst.csrf()})
            self.assertEqual(r.status_code, 302)
            page = inst.page(r.headers["Location"])
            self.assertIn("could not be asked to stop", page)
            self.assertIn("Stop it on the server PC instead", page)

    def test_without_the_form_token_nothing_stops(self):
        with HostInstall() as inst:
            inst.sign_in()
            r = inst.client.post(BASE + "/server/stop", data={"csrf": "wrong"})
            self.assertNotEqual(r.status_code, 200)
            self.assertFalse(os.path.exists(inst.path("run/stop.request")))

    def test_in_containers_the_page_names_the_command_instead(self):
        with HostInstall(host_install=False) as inst:
            inst.sign_in()
            page = inst.page(BASE + "/server")
            self.assertIn("./opendmtq down", page)
            self.assertNotIn("Stop the server", page)
            self.assertEqual(inst.client.post(BASE + "/server/stop", data={"csrf": inst.csrf()}).status_code, 404)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PlayersTest(unittest.TestCase):
    """An account for each player: made on the page, its password shown once."""

    def make(self, inst, name):
        return inst.client.post(BASE + "/setup/player", data={"csrf": inst.csrf(), "name": name})

    def test_an_account_is_made_and_its_password_shown_once(self):
        with HostInstall() as inst:
            inst.sign_in()
            self.assertEqual(self.make(inst, "player1").status_code, 302)
            page = inst.page(BASE + "/setup?step=players")
            # The Accounts page's own words for it, the name in quotes.
            self.assertIn("Account “player1” made", page)
            password = re.search(r'<dd><code>([^<]+)</code></dd>', page).group(1)
            self.assertIn("ID: player1", page)
            self.assertIn("Accounts so far: 1.", page)
            # Shown once: the next visit has the form only.
            self.assertNotIn(password, inst.page(BASE + "/setup?step=players"))
            con = sqlite3.connect(admin.core.DB)
            try:
                self.assertEqual(con.execute("SELECT note FROM SiteUser WHERE name = 'player1'").fetchone(),
                                 ("made in the setup",))
            finally:
                con.close()

    def test_the_setups_note_reads_in_the_readers_language(self):
        # Made from the page in Korean, the note is kept in English, as the API gives it, and the Accounts page shows it in
        # its reader's language; one an earlier version kept in Korean reads in English to an English reader too.
        with HostInstall() as inst:
            inst.sign_in()
            inst.client.set_cookie("opendmtq_lang", "ko")
            self.make(inst, "player1")
            con = sqlite3.connect(admin.core.DB)
            try:
                self.assertEqual(con.execute("SELECT note FROM SiteUser WHERE name = 'player1'").fetchone(), ("made in the setup",))
                con.execute("UPDATE SiteUser SET note = '설정에서 만듦'")
                con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES ('typed', 'x', 'Minho''s phone', 0, 0, 0)")
                con.commit()
            finally:
                con.close()
            self.assertIn("설정에서 만듦", inst.page(BASE + "/accounts"))
            inst.client.set_cookie("opendmtq_lang", "en")
            page = inst.page(BASE + "/accounts")
            self.assertIn("made in the setup", page)
            self.assertNotIn("설정에서 만듦", page)
            # A note typed by hand is the owner's words, in no language of ours.
            self.assertIn("Minho&#39;s phone", page)

    def test_the_password_never_goes_into_the_sessions_cookie(self):
        with HostInstall() as inst:
            inst.sign_in()
            self.make(inst, "player2")
            with inst.client.session_transaction(path=BASE + "/") as sess:
                kept = json.dumps(dict(sess))
            page = inst.page(BASE + "/setup?step=players")
            password = re.search(r'<dd><code>([^<]+)</code></dd>', page).group(1)
            self.assertNotIn(password, kept)

    def test_a_bad_or_taken_id_is_refused(self):
        with HostInstall() as inst:
            inst.sign_in()
            self.make(inst, "player1")
            # Its password, shown once, is seen.
            inst.page(BASE + "/setup?step=players")
            for name in ("player1", "x", "has space", "admin"):
                r = self.make(inst, name)
                self.assertEqual(r.status_code, 302, name)
                self.assertNotIn('class="card account-made"', inst.page(r.headers["Location"]), name)
            self.assertEqual(admin.auth.accounts_count()[0], 1)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AppStepTest(unittest.TestCase):
    """The app for this address, built as the App page builds it, and what to do on the phone."""

    def build(self, inst):
        started = {}

        def start_job(kind, cmd, env=None, **details):
            started.update(kind=kind, cmd=cmd, details=details)
            return "b1"

        with mock.patch.object(admin.jobs, "start_job", start_job):
            r = inst.client.post(BASE + "/setup/build", data={"csrf": inst.csrf()})
        return r, started

    def test_the_build_is_for_this_servers_address(self):
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.sign_in()
            r, job = self.build(inst)
            self.assertIn("job=b1", r.headers["Location"])
            self.assertEqual(job["kind"], "build")
            self.assertEqual(job["cmd"][-4:], ["opendmtq_tools.builder", "--force", "--host", HOST])

    def test_no_client_no_build(self):
        with HostInstall() as inst:
            inst.sign_in()
            r, job = self.build(inst)
            self.assertEqual(job, {})
            page = inst.page(r.headers["Location"])
            self.assertRegex(page, r'data-again data-label="[^"]*"\s+disabled')
            # On this PC the first step imports it.
            self.assertIn(f'<a href="{BASE}/setup?step=files">Import it in the first step</a>', page)

    def test_a_build_that_failed_for_want_of_a_client_is_the_setups_line_not_an_alarm(self):
        with HostInstall() as inst:
            # The builder at the start of a server with nothing imported yet, a minute before the setup.
            inst.status(state="failed", error="no base APK in data/apk/base", time=int(time.time()) - 60)
            inst.sign_in()
            page = inst.page(BASE + "/")
            self.assertIn("The server is not set up yet", page)
            self.assertNotIn("alert bad", page)
            self.assertNotIn("no base APK in data/apk/base", inst.page(BASE + "/setup?step=app"))
            # The client imported since: that failure was for want of it and says nothing now, here or on the status
            # page.
            inst.write("apk/base/client.apk", "PK")
            with mock.patch.object(admin.songs, "has_game_data", lambda: True):
                self.assertNotIn("alert bad", inst.page(BASE + "/"))
                self.assertNotIn("no base APK in data/apk/base", inst.page(BASE + "/setup?step=app"))
                # A build that fails after it is the owner's to know, with why.
                inst.status(state="failed", error="smali: expected 1 match(es), found 0", time=int(time.time()) + 2)
                self.assertIn("alert bad", inst.page(BASE + "/"))
                self.assertIn("The last build failed. smali: expected 1 match(es), found 0.",
                              inst.page(BASE + "/setup?step=app"))

    def test_a_failure_with_no_app_on_offer_does_not_promise_one(self):
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.status(state="failed", error="smali: expected 1 match(es), found 0", time=int(time.time()) + 2)
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("The last build failed. smali", page)
            self.assertNotIn("Players still get this one", page)

    def test_nothing_is_asked_about_the_runtime_for_newer_phones(self):
        # The builder gets it by itself: nobody should have to know it exists.
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertNotIn('name="runtime"', page)
            self.assertNotIn("Pixel 7", page)
            started = {}

            def start_job(kind, cmd, env=None, **details):
                started.update(cmd=cmd)
                return "job1"

            with mock.patch.object(admin.jobs, "start_job", start_job):
                inst.client.post(BASE + "/setup/build", data={"csrf": inst.csrf()})
            self.assertIn("opendmtq_tools.builder", started["cmd"])

    def test_a_failed_try_at_the_runtime_is_said_on_the_page(self):
        with HostInstall() as inst:
            inst.write("apk/runtime-error.txt", "could not fetch it: no network")
            inst.sign_in()
            self.assertIn("could not fetch it: no network", inst.page(BASE + "/setup?step=app"))

    def test_a_runtime_refused_for_its_signature_is_said_in_the_pages_words(self):
        # DEP-63: what runtime.py notes in English for a zip that is not the one the release signed, said on the setup page
        # in its own language, inside the line about what newer phones need.
        with HostInstall() as inst:
            inst.write("apk/runtime-error.txt",
                       "opendmtq-phone-runtime-0.11.0-android-arm64-armv7.zip is not the file the release signed")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("could not be added: opendmtq-phone-runtime-0.11.0-android-arm64-armv7.zip is not the file the "
                          "OpenDMTQ release signed, so the server did not take it. The app runs only", page)
            inst.client.set_cookie("opendmtq_lang", "ko")
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("넣지 못했습니다: opendmtq-phone-runtime-0.11.0-android-arm64-armv7.zip 파일은 OpenDMTQ 릴리스가 "
                          "서명한 파일이 아니어서 서버가 받지 않았습니다. 앱은", page)

    def test_with_the_runtime_in_place_the_page_says_so(self):
        with HostInstall() as inst:
            os.makedirs(inst.path("apk/arm32"))
            inst.write("apk/arm32/bundle.json", "{}")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("runs on newer phones too", page)
            self.assertNotIn('name="runtime"', page)

    def test_in_a_container_too_a_failure_says_what_to_do(self):
        with HostInstall(host_install=False) as inst:
            inst.write("apk/runtime-error.txt", "could not fetch it: no network")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("could not fetch it: no network", page)
            self.assertIn("opendmtq-phone-runtime zip in data/apk", page)

    def test_a_build_already_running_is_followed_not_started_again(self):
        with HostInstall() as inst, mock.patch.object(admin.jobs, "running_build", lambda: {"id": "b0"}):
            inst.write("apk/base/client.apk", "PK")
            inst.sign_in()
            _, job = self.build(inst)
            self.assertEqual(job, {})

    def test_the_servers_own_build_is_followed_and_not_started_twice(self):
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            # The builder the server runs at its start, part-way.
            inst.status(state="building")
            inst.sign_in()
            _, job = self.build(inst)
            self.assertEqual(job, {})
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn("Building the app.", page)
            # The page looks again every 5 seconds (admin.js, data-reload) until it is done.
            self.assertIn('data-reload="5000"', page)
            self.assertRegex(page, r'data-again data-label="[^"]*"\s+disabled')
            # A status left by a run that was cut off is no build, and neither is one for another address.
            inst.status(state="building", time=int(time.time()) - admin.apps.STALE_BUILD - 5)
            self.assertFalse(setup.builder_running())
            inst.status(state="building", host="192.168.0.99")
            self.assertFalse(setup.builder_running())

    def test_an_app_built_from_a_client_since_removed_still_counts_and_only_a_new_build_needs_it(self):
        with HostInstall() as inst:
            inst.app_for(HOST)
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            # Ready, said once: not "no app yet" beside it.
            self.assertIn(f"The app for {HOST} is ready.", page)
            self.assertNotIn("No Android app of the game yet", page)
            self.assertIn("The app above still works", page)

    def test_an_app_ready_without_its_client_is_a_note_not_an_error(self):
        # Players get the app; only building it again needs the game's Android app, which was taken away: said as a plain
        # note, not in the red box of something wrong (ADM-244).
        with HostInstall() as inst:
            inst.app_for(HOST)
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn(f"The app for {HOST} is ready.", page)
            said = re.search(r'<p class="([a-z -]+)" role="status"><span class="lamp ([a-z]+)"></span><span>The app above still works', page)
            self.assertIsNotNone(said, page)
            self.assertEqual(said.groups(), ("state-line", "wait"))

    def test_with_the_app_ready_the_step_says_so_and_no_steps_of_how_to_play(self):
        # The step's state and its button; how players install the app and play is the docs' (install.md, play.md), not
        # a list on the page, with or without the code the build made (the Status page's Add a player card has that)
        # (ADM-201).
        with HostInstall() as inst:
            inst.write("apk/base/client.apk", "PK")
            inst.app_for(HOST)
            inst.write("apk/out/download-qr.svg", "<svg/>")
            inst.sign_in()
            page = inst.page(BASE + "/setup?step=app")
            self.assertIn(f"The app for {HOST} is ready.", page)
            for gone in ("On each phone", "in the browser", "Sign in with the player's account", "Start the game", 'class="setup-phone"'):
                self.assertNotIn(gone, page)


if __name__ == "__main__":
    unittest.main()
