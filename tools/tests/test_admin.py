"""Tests for the admin pages: what the dashboard says about the builder's last run, and the copies of
the public site's stylesheet, fonts and icon kept for when the game server is down.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import ast
import csv
import datetime
import errno
import gzip
import hashlib
import html
import importlib.util
import io
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from opendmtq_tools import server_data
from tests import admin_db

HAVE_FLASK = importlib.util.find_spec("flask") is not None
if HAVE_FLASK:
    from opendmtq_tools import admin

HOST = "192.168.0.10"


class Install:
    """The folders the admin service works on, in a temporary folder, and a signed-in test client. database: the server's
    database made as its start makes one (every table of the schema: the admin pages make none of their own since 0.12.0);
    False for a server whose database is not there yet."""

    def __init__(self, database=True):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for d in ("state", "apk/out", "backups", "custom"):
            os.makedirs(os.path.join(self.root, d))
        # The database's file, for a test's own looks at it (admin_db).
        self.db = self.path("state/dmtq.db3")
        if database:
            admin_db.make(self.db)

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, text):
        with open(self.path(rel), "w", encoding="utf-8") as f:
            f.write(text)

    def status(self, **fields):
        """data/apk/out/build.json as the builder writes it."""
        self.write("apk/out/build.json", json.dumps({"host": HOST, "time": int(time.time()), **fields}))

    def app_for(self, host):
        """An app the public page offers, built for host."""
        self.write("apk/out/OpenDMTQ-x.apk", "app")
        self.write("apk/out/latest.json", json.dumps({"file": "OpenDMTQ-x.apk", "host": host,
                                                      "built_at": "2026-11-01T08:00:00"}))

    def __enter__(self):
        self._patch = mock.patch.multiple(
            admin.core, DB=self.path("state/dmtq.db3"), APK=self.path("apk"), BACKUPS=self.path("backups"),
            PUBLIC_HOST=HOST, PASSWORD="pw", server_health=lambda fresh=False: None)
        self._patch.start()
        # Another server: nothing of the last one's in this process's memory (its cookie's key, its sign-ins).
        admin.core._kept_key = False
        admin.auth._sessions.clear()
        admin.auth._seen.clear()
        self._copies = mock.patch.object(admin.assets, "SITE_COPIES", self.path("state/admin-cache"))
        self._copies.start()
        self._songs = mock.patch.object(admin.songs, "CUSTOM", self.path("custom"))
        self._songs.start()
        # A page's form waits for its job (a backup, a restore, a change to the songs) long enough on any machine: the
        # tests read what it did right after. PageJobsTest takes the wait away to follow one.
        self._wait = mock.patch.object(admin.jobs, "PAGE_WAIT", 30)
        self._wait.start()
        self.client = admin.app.test_client()
        return self

    def sign_in(self):
        r = self.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"})
        assert r.status_code == 302, r.status_code

    def __exit__(self, *exc):
        # A job that still writes (the last line of one a test has seen the end of, a build it began): on this install's own files.
        # (One another copy of the admin pages runs has no end here.)
        for job in list(admin.jobs._jobs.values()):
            if "ended" in job:
                job["ended"].wait(10)
        self._wait.stop()
        self._songs.stop()
        self._copies.stop()
        self._patch.stop()
        # Copies kept in memory belong to this install only.
        admin.assets._css.clear()
        # The service's own threads (the machine's figures, the app's icon) may put a file into a folder that is just being emptied.
        for left in range(20, -1, -1):
            try:
                self._tmp.cleanup()
                break
            except OSError:
                if not left:
                    raise
                time.sleep(0.1)
        return False


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OwnerOnSiteTest(unittest.TestCase):
    """The owner's ID and password from .env open the players' site too (ServerKey owner in the server's database, which
    the site reads: ADM-405; owner.pass beside it until 0.12.0), and a refused sign-in is noted in the log of changes
    whatever the reason (ADM-104)."""

    def read(self, inst):
        """The owner's account as the site reads it: [ID, the password's hash], or None."""
        kept = admin_db.secret(inst.db, "owner")
        return [json.loads(kept)["name"], json.loads(kept)["pass"]] if kept else None

    def test_written_as_the_accounts_table_keeps_a_password(self):
        with Install() as inst:
            admin.auth.owner_file_write()
            name, stored = self.read(inst)
            self.assertEqual(name, "admin")
            self.assertTrue(stored.startswith("pbkdf2_sha256$"))
            self.assertTrue(admin.auth.account_pass_ok(stored, "pw"))
            # In the database only (a backup leaves its secrets out): no file beside it.
            self.assertFalse(os.path.exists(inst.path("state/owner.pass")))

    def test_kept_over_a_restart_and_new_with_a_new_password(self):
        with Install() as inst:
            admin.auth.owner_file_write()
            first = self.read(inst)
            # A start with the same .env: the same file, so a sign-in on the site outlives it.
            admin.auth.owner_file_write()
            self.assertEqual(self.read(inst), first)
            # A new password in .env: the old one no longer opens the site.
            with mock.patch.object(admin.core, "PASSWORD", "new-pw"):
                admin.auth.owner_file_write()
            self.assertNotEqual(self.read(inst), first)
            self.assertTrue(admin.auth.account_pass_ok(self.read(inst)[1], "new-pw"))
            # A process that was given no password knows nothing of the owner's account: it stays.
            with mock.patch.object(admin.core, "PASSWORD", ""), mock.patch.object(admin.core, "PASSWORD_GIVEN", False):
                self.assertEqual(admin.auth.owner_file_write(), "kept")
            self.assertTrue(admin.auth.account_pass_ok(self.read(inst)[1], "new-pw"))
            # An empty one given, where none is set any more: no owner on the site either.
            with mock.patch.object(admin.core, "PASSWORD", ""), mock.patch.object(admin.core, "PASSWORD_GIVEN", True):
                admin.auth.owner_file_write()
            self.assertIsNone(self.read(inst))

    def test_a_throttled_sign_in_is_noted(self):
        with Install() as inst:
            try:
                for _ in range(admin.auth.PER_IP + 1):
                    inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "wrong"})
            finally:
                # The throttle is the process's: the other tests sign in from the same address.
                admin.auth._failures.clear()
                admin.auth._all_failures.clear()
            whats = [c["what"] for c in admin_db.changes(inst.db)]
            self.assertIn("login:throttled", whats)

    def test_no_header_lets_a_visit_past_the_overall_limit(self):
        # Through the server (the test client's address as the server's), wrong passwords from enough addresses together
        # hold every sign-in up: also one that says it is the server PC's own (X-Server-PC, once believed from the server),
        # with the right password.
        with Install() as inst, mock.patch.object(admin.auth, "server_addresses", lambda: {"127.0.0.1"}):
            try:
                for n in range(admin.auth.OVERALL):
                    inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "wrong"},
                                     headers={"X-Real-IP": "198.51.100.%d" % n})
                r = inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"},
                                     headers={"X-Real-IP": "192.0.2.10", "X-Server-PC": "yes"})
            finally:
                # The throttle is the process's: the other tests sign in from the same address.
                admin.auth._failures.clear()
                admin.auth._all_failures.clear()
            self.assertEqual(r.status_code, 200)
            self.assertIn(admin.strings.STRINGS["en"]["login.throttled"], r.get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SessionsOverRestartTest(unittest.TestCase):
    """A sign-in outlives a restart of the server (its cookie's key and the open sign-ins are kept in the server's
    database: ServerKey admin_cookie, AdminSession); signing out still ends one for good (ADM-106; ADM-403: in the
    database, so that another replica takes the same cookie and a sign-out ends it everywhere)."""

    def restart(self):
        """What a restart leaves: the process's memory gone (its sign-ins kept for a database that could not take them,
        the cookie's key it read), what the database keeps read again."""
        admin.auth._sessions.clear()
        admin.core._kept_key = False

    def test_a_sign_in_outlives_a_restart(self):
        with Install() as inst:
            inst.sign_in()
            self.restart()
            r = inst.client.get("/opendmtq/admin/", follow_redirects=False)
            self.assertEqual(r.status_code, 200, r.headers.get("Location"))
            # Kept as its id's hash alone, with who and until when: the id itself is in the browser's cookie only.
            with inst.client.session_transaction("/opendmtq/admin/") as kept:
                sid = kept["sid"]
            rows = admin_db.rows(inst.db, "SELECT id_hash, who FROM AdminSession")
            self.assertEqual(rows, [(admin.auth.session_hash(sid), "admin")])
            self.assertNotIn(sid, json.dumps(rows))

    def test_signing_out_ends_it_for_good(self):
        with Install() as inst:
            inst.sign_in()
            # The cookie's own path: these pages' address.
            with inst.client.session_transaction("/opendmtq/admin/") as kept:
                sid, csrf = kept["sid"], kept["csrf"]
            inst.client.post("/opendmtq/admin/logout", data={"csrf": csrf})
            self.restart()
            self.assertEqual(admin_db.rows(inst.db, "SELECT id_hash FROM AdminSession WHERE id_hash = ?",
                                           (admin.auth.session_hash(sid),)), [])
            r = inst.client.get("/opendmtq/admin/", follow_redirects=False)
            self.assertEqual(r.status_code, 302)

    def test_one_run_out_is_not_brought_back(self):
        with Install() as inst:
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as kept:
                sid = kept["sid"]
            # Its end came: the same cookie counts for nothing.
            admin_db.run(inst.db, "UPDATE AdminSession SET until = ?", (int(time.time()) - 1,))
            self.restart()
            self.assertIsNone(admin.auth.session_until(sid))
            self.assertEqual(inst.client.get("/opendmtq/admin/", follow_redirects=False).status_code, 302)

    def test_the_cookies_key_is_kept(self):
        with Install() as inst:
            first = admin.core.session_key()
            self.assertEqual(admin.core.session_key(), first)
            self.assertEqual(len(first), 32)
            # In the database, where every replica reads the same one; no file beside it.
            self.assertEqual(admin_db.secret(inst.db, "admin_cookie"), first.hex())
            self.assertFalse(os.path.exists(inst.path("state/admin-session.key")))

    def test_a_database_that_cannot_keep_a_sign_in_still_lets_the_owner_in(self):
        # A damaged database is what a restore is for: the owner signs in all the same, for this run (ADM-404).
        with Install(database=False) as inst:
            with open(inst.db, "wb") as f:
                f.write(b"not a database" * 100)
            inst.sign_in()
            self.assertEqual(inst.client.get("/opendmtq/admin/backups", follow_redirects=False).status_code, 200)
            self.assertTrue(admin.auth._sessions)
            admin.auth._sessions.clear()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class NamesTest(unittest.TestCase):
    """What the server hands out and keeps is named for what it is, in the release's files' order and in lower case
    (API-42, DEP-57): the phone app, backups, the players' and plays' files, the request log, a recording. Backups named
    before 0.11.0, and in capitals by its first builds, still count, and the newest are kept whichever way they are
    named; builds of the app named before are listed and pruned with the new ones."""

    def test_the_phone_app(self):
        from opendmtq_tools import patch_apk
        self.assertEqual(patch_apk.app_file_name("192.168.1.10:8791", "2026.11.17"),
                         "opendmtq-phone-app-2026.11.17-android-192.168.1.10-8791.apk")
        # An address written in capitals: the name in lower case all the same.
        self.assertEqual(patch_apk.app_file_name("MyServer.Example.com:8791", "2026.11.17"),
                         "opendmtq-phone-app-2026.11.17-android-myserver.example.com-8791.apk")

    def test_builds_named_before_are_listed_and_pruned_with_the_new_ones(self):
        from opendmtq_tools import patch_apk
        with Install() as inst:
            out = inst.path("apk/out")
            os.makedirs(out, exist_ok=True)
            # One named as 0.10.0 named them, one as 0.11.0's first builds did, one as now: oldest to newest.
            names = ["OpenDMTQ-192.168.1.10-8791-v2026.11.01.apk", "OpenDMTQ-Phone-App-2026.11.10-android-192.168.1.10-8791.apk",
                     "opendmtq-phone-app-2026.11.17-android-192.168.1.10-8791.apk"]
            for i, name in enumerate(names):
                with open(os.path.join(out, name), "wb") as f:
                    f.write(b"PK")
                os.utime(os.path.join(out, name), (1_700_000_000 + i, 1_700_000_000 + i))
            self.assertEqual(sorted(b["file"] for b in admin.apps.builds()), sorted(names))
            # Two kept: the oldest goes, whichever way it is named.
            patch_apk.prune_builds(out, keep=2)
            self.assertEqual(sorted(os.listdir(out)), sorted(names[1:]))

    def test_a_backup(self):
        with Install():
            self.assertRegex(os.path.basename(admin.backups.new_backup_path("manual")),
                             r"^opendmtq-server-backup-\d{8}-\d{6}-manual\.tar\.gz$")

    def test_the_newest_are_kept_whichever_way_they_are_named(self):
        old = ["opendmtq-20261101-120000-manual.tar.gz", "opendmtq-20261116-120000-daily.tar.gz"]
        capitals = ["OpenDMTQ-Server-Backup-20261105-120000-manual.tar.gz"]
        new = ["opendmtq-server-backup-20261110-120000-manual.tar.gz", "opendmtq-server-backup-20261117-120000-daily.tar.gz"]
        self.assertEqual(server_data.by_stamp(old + capitals + new),
                         ["opendmtq-20261101-120000-manual.tar.gz", "OpenDMTQ-Server-Backup-20261105-120000-manual.tar.gz",
                          "opendmtq-server-backup-20261110-120000-manual.tar.gz", "opendmtq-20261116-120000-daily.tar.gz",
                          "opendmtq-server-backup-20261117-120000-daily.tar.gz"])

    def test_the_daily_ones_kept_are_the_newest_whichever_way_they_are_named(self):
        # Seven daily backups named before 0.11.0 and one named since: the oldest old one goes.
        old = [f"opendmtq-202611{d:02d}-030000-auto.tar.gz" for d in range(1, 8)]
        new = "opendmtq-server-backup-20261117-030000-auto.tar.gz"
        self.assertEqual(server_data.old_backups(old + [new]), old[:1])

    def test_the_players_file(self):
        with Install() as inst:
            # A server's database with its players, as the safety checks make one.
            SafetyTest.database(self, inst)
            inst.sign_in()
            r = inst.client.get("/opendmtq/admin/players?csv=1")
            self.assertEqual(r.status_code, 200)
            self.assertRegex(r.headers["Content-Disposition"], r'filename="opendmtq-server-players-\d{8}\.csv"')


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LogsPageTest(unittest.TestCase):
    def page(self, files):
        """The logs page over these files: name to (text, age in seconds)."""
        with Install() as inst, mock.patch.object(admin.core, "LOGS", inst.path("state")):
            now = time.time()
            for name, (text, age) in files.items():
                inst.write(f"state/{name}", text)
                os.utime(inst.path(f"state/{name}"), (now - age, now - age))
            inst.sign_in()
            return inst.client.get("/opendmtq/admin/logs").get_data(as_text=True)

    def test_a_small_file_keeps_its_first_line(self):
        self.assertIn("first-request", self.page({"access.log": ("first-request\n", 0)}))

    def test_the_file_being_written_can_be_any_of_the_three(self):
        # rotatelogs -n 3 goes on to access.log.1 when access.log is full: the page must not freeze at that point.
        page = self.page({"access.log": ("old-request\n", 100), "access.log.1": ("new-request\n", 0)})
        self.assertIn("new-request", page)
        self.assertIn("old-request", page)
        # In the list itself (the charts above it count them too).
        rows = page[page.index('id="log-rows"'):]
        self.assertLess(rows.index("new-request"), rows.index("old-request"))

    def test_the_follow_gets_nothing_until_a_request_comes_in(self):
        # Keep updating asked for the whole list every 4 seconds (263 KB at the most it shows, uncompressed on this port):
        # now it asks with the tag of what it has, and gets 304 and nothing while no request came in, and the list
        # compressed when one did.
        with Install() as inst, mock.patch.object(admin.core, "LOGS", inst.path("state")):
            inst.write("state/access.log", '203.0.113.5 - - [10/Nov/2026:08:00:00 +0000] "GET /a HTTP/1.1" 200 10 "-" "curl/8"\n')
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/logs").get_data(as_text=True)
            have = re.search(r'<div id="log-rows" data-have="([^"]+)"', page).group(1).replace("&#34;", '"')
            self.assertRegex(have, r'^W/"[0-9a-f]{32}"$')
            r = inst.client.get("/opendmtq/admin/logs?rows=1", headers={"If-None-Match": have})
            self.assertEqual((r.status_code, r.get_data()), (304, b""))
            # A new request in the log: the list again, compressed for a browser that takes it, under a new tag.
            with open(inst.path("state/access.log"), "a", encoding="utf-8") as f:
                f.write('203.0.113.6 - - [10/Nov/2026:08:00:05 +0000] "GET /b HTTP/1.1" 200 10 "-" "curl/8"\n')
            r = inst.client.get("/opendmtq/admin/logs?rows=1", headers={"If-None-Match": have, "Accept-Encoding": "gzip, deflate"})
            self.assertEqual((r.status_code, r.headers["Content-Encoding"]), (200, "gzip"))
            listed = gzip.decompress(r.get_data()).decode()
            self.assertIn("/b", listed)
            self.assertNotEqual(r.headers["ETag"], have)
            # Without gzip, the list as it is.
            self.assertIn("/b", inst.client.get("/opendmtq/admin/logs?rows=1").get_data(as_text=True))

    def test_the_oldest_file_is_left_out(self):
        # It is about to be overwritten, and the two newest are what the page has room for.
        page = self.page({"access.log": ("a-request\n", 50), "access.log.1": ("b-request\n", 0), "access.log.2": ("c-request\n", 100)})
        self.assertNotIn("c-request", page)

@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OwnerIdTest(unittest.TestCase):
    """An owner's ID (ADMIN_USER) the players' site does not take (an e-mail address, a space, Hangul, more than 40):
    the admin pages open with it, the site answers "Wrong ID or password"; the Status page says so with the rule and what
    to change, in both languages (ADM-228; before, it said nothing)."""

    def test_the_status_page_says_an_id_the_site_does_not_take(self):
        # (One longer than 40 signs in nowhere: these pages take 40 characters of an ID typed. The starts say it.)
        for user, said in (("mina@home.example", True), ("owner one", True), ("김세나", True),
                           ("admin", False), ("mina.home_2-x", False), ("x" * 40, False)):
            with Install() as inst, mock.patch.object(admin.core, "ADMIN_USER", user):
                inst.client.post("/opendmtq/admin/login", data={"name": user, "password": "pw"})
                page = html.unescape(inst.client.get("/opendmtq/admin/").get_data(as_text=True))
                english = (f"The owner's ID, {user}, cannot sign in to the players' site: an ID there is 1 to 40 letters "
                           "(A-Z, a-z), digits, ., _ or -. Change ADMIN_USER (admin.user in the Helm chart) and start the "
                           "server again.")
                self.assertEqual(english in page, said, user)
                if said:
                    inst.client.set_cookie("opendmtq_lang", "ko")
                    page = html.unescape(inst.client.get("/opendmtq/admin/").get_data(as_text=True))
                    # The ID after a colon: no particle to fit to how it ends.
                    self.assertIn(f"소유자 아이디로 플레이어 사이트에 로그인할 수 없습니다: {user}. 사이트에서 쓰는 아이디는 "
                                  "영문(A-Z, a-z), 숫자, 마침표(.), 밑줄(_), 하이픈(-)으로 된 1~40자입니다.", page)

    def test_the_rule_is_the_sites(self):
        # The pattern the site's PHP takes the owner's ID by (server/portal/auth.php site_owner(), from ServerKey owner's
        # name) is the admin pages'.
        from opendmtq_tools import owner
        with open("/server/portal/auth.php", encoding="utf-8") as f:
            site = re.search(r"preg_match\('/\^(.*?)\$/', \$kept\['name'\]\)", f.read())
        self.assertEqual(site.group(1), owner.OWNER_ID.pattern)


class BuildStatusTest(unittest.TestCase):
    def dashboard(self, inst):
        inst.sign_in()
        return inst.client.get("/opendmtq/admin/").get_data(as_text=True)

    def test_a_failed_rebuild_shows_with_the_app_phones_still_get(self):
        # The app for this address exists, but the last rebuild (a new patcher, base APK, runtime
        # bundle or key) failed: every ./opendmtq up stops on it, so the owner must see why. (With the client it is built
        # from: without one a build's failure is the setup's step, NewServerPagesTest.)
        with Install() as inst, mock.patch.object(admin.setup, "has_base_apk", lambda: True):
            inst.app_for(HOST)
            inst.status(state="failed", error="smali: the clipboard read as empty: expected 1 match(es), found 0; unsupported base APK")
            page = self.dashboard(inst)
            self.assertIn("expected 1 match(es), found 0", page)
            self.assertIn("OpenDMTQ-x.apk", page)

    def test_a_build_cut_off_long_ago_counts_as_failed(self):
        # The portal tells players after fifteen minutes that the app could not be built; the owner's
        # page must not say only that none was built yet.
        with Install() as inst:
            inst.status(state="building", time=int(time.time()) - admin.apps.STALE_BUILD - 60)
            self.assertIn("stopped part-way", admin.apps.build_error())

    def test_a_build_under_way_is_no_failure(self):
        with Install() as inst:
            inst.status(state="building")
            self.assertIsNone(admin.apps.build_error())

    def test_another_address_is_not_this_one(self):
        with Install() as inst:
            inst.write("apk/out/build.json", json.dumps({"state": "failed", "host": "10.0.0.1", "error": "x"}))
            self.assertIsNone(admin.apps.build_error())

    def build_command(self, inst, host):
        """The command the App page starts for a build for host."""
        inst.sign_in()
        # The session cookie is for the admin pages' address only.
        with inst.client.session_transaction("/opendmtq/admin/") as session:
            csrf = session["csrf"]
        base = inst.path("apk/base")
        os.makedirs(base, exist_ok=True)
        inst.write("apk/base/client.apk", "apk")
        with mock.patch.object(admin.jobs, "start_job", return_value="job") as start:
            inst.client.post("/opendmtq/admin/app", data={"csrf": csrf, "host": host})
        return start.call_args[0][1]

    def test_a_build_for_this_address_goes_through_the_builder(self):
        # So that build.json tells its outcome: a failure shown above would otherwise stay after a
        # build made here succeeded.
        with Install() as inst:
            cmd = self.build_command(inst, HOST)
            self.assertIn("opendmtq_tools.builder", cmd)
            self.assertIn("--force", cmd)

    def test_a_build_for_another_address_keeps_the_public_app(self):
        with Install() as inst:
            cmd = self.build_command(inst, "friend.example.com")
            self.assertIn("opendmtq_tools.patch_apk", cmd)
            self.assertIn("--keep-latest", cmd)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AppPageTest(unittest.TestCase):
    """The App page: the app players get, said once at the top, and every other build with why it is not that one."""

    @staticmethod
    def build(inst, name, host, when, offered=False):
        """A build as the patcher leaves one: the file and its manifest; the offered one is latest.json too."""
        inst.write(f"apk/out/{name}", "app")
        manifest = json.dumps({"file": name, "host": host, "built_at": when, "label": f"TECHNIKA Q ({host})"})
        inst.write(f"apk/out/{name}.json", manifest)
        if offered:
            inst.write("apk/out/latest.json", manifest)

    @staticmethod
    def page(inst):
        inst.sign_in()
        return inst.client.get("/opendmtq/admin/app").get_data(as_text=True)

    def test_no_app_yet_says_so_and_offers_a_build(self):
        # With the client to build from (without one, the build waits for it: NewServerPagesTest).
        with Install() as inst, mock.patch.object(admin.setup, "has_base_apk", lambda: True):
            page = self.page(inst)
            self.assertIn("No app yet. Build one for this server.", page)
            self.assertIn("No other builds.", page)
            # Nothing to download, and nothing to clear away.
            self.assertNotIn("/opendmtq/admin/app/download/", page)
            self.assertNotIn("/opendmtq/admin/app/prune", page)

    def test_an_installer_that_could_not_be_downloaded_is_said_with_its_next_try(self):
        # DEP-364: the installer's fetch that failed within the day, while the site hands out none: when, the next try by
        # itself, and that a build now tries at once, in both languages (before, it said nothing: core.refusal leaves a fetch
        # that only failed out, and the site went without the installer for a day).
        with Install() as inst, mock.patch.object(admin.setup, "has_base_apk", lambda: True):
            inst.write("apk/client-windows-error.txt", "could not fetch https://example.com/x-setup.exe: HTTP Error 618\n")
            page = self.page(inst)
            # ADM-567: a state line by its waiting lamp, not among the page's explanations (before: a grey line, no lamp).
            self.assertRegex(page, r'<p class="state-line" role="status"><span class="lamp wait"></span><span>The installer for '
                                   r'Windows could not be downloaded (\d+ min ago|just now)\. '
                                   r"The app(&#39;|')s next build after \d\d-\d\d \d\d:\d\d tries again; building it now tries at "
                                   r"once\.</span></p>")
            inst.client.get("/opendmtq/admin/lang?to=ko&next=/opendmtq/admin/app")
            page = inst.client.get("/opendmtq/admin/app").get_data(as_text=True)
            self.assertIn("Windows용 설치 파일을 다운로드하지 못했습니다(", page)
            # Without the game's client no app is built, and the installer comes with a build: nothing to say.
            with mock.patch.object(admin.setup, "has_base_apk", lambda: False):
                self.assertNotIn("설치 파일을 다운로드하지 못했습니다", inst.client.get("/opendmtq/admin/app").get_data(as_text=True))
            # With an app on offer: a state of the offer's, its own state line in its facts, as its "up to date" line
            # (ADM-567; before: a line apart, its lamp at the card's edge and its words larger than the offer's).
            inst.client.get("/opendmtq/admin/lang?to=en&next=/opendmtq/admin/app")
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            page = inst.client.get("/opendmtq/admin/app").get_data(as_text=True)
            facts = page.split('<div class="offer-text">', 1)[1].split("</div>", 1)[0]
            self.assertRegex(facts, r'<span class="offer-state" role="status"><span class="lamp wait"></span>The installer for '
                                    r"Windows could not be downloaded")
            self.assertNotIn('<p class="state-line" role="status"><span class="lamp wait"></span><span>The installer', page)
            # A day on, or an installer handed out: nothing to say.
            old = time.time() - 25 * 3600
            os.utime(inst.path("apk/client-windows-error.txt"), (old, old))
            inst.client.get("/opendmtq/admin/lang?to=ko&next=/opendmtq/admin/app")
            self.assertNotIn("설치 파일을 다운로드하지 못했습니다", inst.client.get("/opendmtq/admin/app").get_data(as_text=True))

    def test_the_offered_app_is_at_the_top_and_the_others_say_why_not(self):
        # With the client to build from: the card for another address shows then (ADM-551).
        with Install() as inst, mock.patch.object(admin.setup, "has_base_apk", lambda: True):
            self.build(inst, "OpenDMTQ-old.apk", HOST, "2026-10-01T08:00:00")
            self.build(inst, "OpenDMTQ-friend.apk", "10.0.0.5:8080", "2026-10-15T08:00:00")
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            page = self.page(inst)
            top, others = page.split("Build for another address", 1)
            # At the top: the offered one, right for this server.
            self.assertIn("OpenDMTQ-new.apk", top)
            self.assertIn(f"Up to date for {HOST}", top)
            self.assertIn('class="lamp on"', top)
            self.assertNotIn("OpenDMTQ-old.apk", top)
            # Below: the two others, each with its reason, and the offered one not again.
            self.assertIn("Replaced by a newer build", others)
            self.assertIn("Another address <code>10.0.0.5:8080</code>", others)
            self.assertNotIn("OpenDMTQ-new.apk", others.split("</table>")[0])
            self.assertIn("/opendmtq/admin/app/prune", others)

    def test_a_build_under_way_is_followed_from_its_log_box(self):
        # admin.js (followJob) follows a job from what its log box says: no script of the page's own, which stopped for good
        # at the first look that failed on the network.
        # With the client to build from: both builds offered, this server's and another address's (ADM-551).
        with Install() as inst, mock.patch.object(admin.setup, "has_base_apk", lambda: True):
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            with admin.jobs._jobs_lock:
                admin.jobs._jobs["b1"] = {"id": "b1", "kind": "build", "state": "running", "log": [], "started": time.time()}
            try:
                inst.sign_in()
                page = inst.client.get("/opendmtq/admin/app?job=b1").get_data(as_text=True)
                self.assertIn('<pre class="log" id="log" data-job="/opendmtq/admin/jobs/b1" data-done="/opendmtq/admin/app?built=b1" '
                              'data-gone="/opendmtq/admin/app">', page)
                self.assertNotIn("fetch(", page)
                # Both build buttons wait for it, and say what they say again if it fails.
                self.assertEqual(re.findall(r'data-again data-label="([^"]*)" disabled', page), ["Build again", "Build"])
                # Signed out meanwhile, the page's own look gets a plain 401 (the page then reloads to the sign-in), not
                # the sign-in page to read as the job.
                inst.client.post("/opendmtq/admin/logout", data={"csrf": self.csrf(inst)})
                r = inst.client.get("/opendmtq/admin/jobs/b1", headers={"X-Requested-With": "fetch"})
                self.assertEqual(r.status_code, 401)
            finally:
                with admin.jobs._jobs_lock:
                    admin.jobs._jobs.pop("b1", None)

    def test_an_offered_app_for_another_address_is_a_problem_at_the_top(self):
        with Install() as inst:
            self.build(inst, "OpenDMTQ-moved.apk", "10.0.0.1", "2026-11-01T08:00:00", offered=True)
            page = self.page(inst)
            self.assertIn('class="lamp bad"', page)
            self.assertIn("Made for another address (10.0.0.1)", page)

    def test_a_failed_rebuild_shows_beside_the_app_players_still_get(self):
        with Install() as inst:
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            inst.status(state="failed", error="smali: expected 1 match(es), found 0")
            with mock.patch.object(admin.setup, "has_base_apk", lambda: True):
                page = self.page(inst)
            self.assertIn('class="lamp wait"', page)
            self.assertIn("The last build failed, and players still get this one. smali: expected 1 match(es), found 0.", page)
            # Its client gone since: the app on offer goes on, and only a new build waits for the client, said as the
            # setup's app step says it (a plain note, no failure).
            inst.status(state="failed", error="no base APK in data/apk/base; run ./opendmtq import <folder> first")
            page = self.page(inst)
            self.assertNotIn("The last build failed", page)
            self.assertNotIn("no base APK", page)
            self.assertIn('<p class="state-line" role="status"><span class="lamp wait"></span><span>No game app to build from yet', page)

    def test_the_pc_clients_updates_show_beside_the_installer(self):
        # API-66: what the site hands the launchers that play here, said on the App page as GET /app/windows/updates gives
        # it, in both languages, and what the builder refused for its signature, in the page's words.
        with Install() as inst:
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            inst.write("apk/out/OpenDMTQ-Setup.exe", "MZ!")
            inst.write("apk/out/windows.json", json.dumps({"file": "OpenDMTQ-Setup.exe", "size": 3, "sha256": "0", "version": "0.8.1",
                                                           "copied_at": "2026-11-09T08:01:00"}))
            # The installer and no updates: the launchers look at GitHub's releases.
            self.assertIn("PC clients look for their updates on GitHub: this server hands out none.", self.page(inst))
            os.makedirs(inst.path("apk/out/updates"))
            files = {}
            for name, size in (("releases.win.json", 10), ("opendmtq.client-0.8.1-full.nupkg", 2048),
                               ("opendmtq.client-0.8.1-delta.nupkg", 1024), ("opendmtq-0.8.1-sha256sums.txt", 20),
                               ("opendmtq-0.8.1-sha256sums.txt.sig", 64)):
                inst.write("apk/out/updates/" + name, "x" * size)
                files[name] = {"size": size, "sha256": "0" * 64}
            inst.write("apk/out/updates.json", json.dumps({"version": "0.8.1", "files": files, "full": "opendmtq.client-0.8.1-full.nupkg",
                                                           "delta": "opendmtq.client-0.8.1-delta.nupkg", "delta_from": "0.8.0",
                                                           "signed_by": "ab" * 32, "source": "the release",
                                                           "kept_at": "2026-11-17T12:00:00"}))
            page = self.page(inst)
            self.assertIn("PC clients that play here update themselves from this server to 0.8.1, which the OpenDMTQ project signed (", page)
            self.assertIn(" from 0.8.0)", page)
            self.assertNotIn("this server hands out none", page)
            inst.client.set_cookie("opendmtq_lang", "ko")
            page = self.page(inst)
            self.assertIn("PC 클라이언트는 이 서버에서 OpenDMTQ 프로젝트가 서명한 0.8.1 버전으로 업데이트합니다(", page)
            self.assertIn("0.8.0 버전에서는 ", page)
            inst.client.set_cookie("opendmtq_lang", "en")
            # A refusal of the builder's, of the updates or of the installer: each said in the page's words.
            inst.write("apk/client-updates-error.txt", "opendmtq.client-0.8.2-full.nupkg is not the file the release signed\n")
            inst.write("apk/client-windows-error.txt", "opendmtq-0.8.2-sha256sums.txt is not signed by the OpenDMTQ project\n")
            page = self.page(inst)
            self.assertIn('<p class="flash bad" role="status">opendmtq.client-0.8.2-full.nupkg is not the file the OpenDMTQ release '
                          'signed, so the server did not take it.</p>', page)
            self.assertIn('<p class="flash bad" role="status">opendmtq-0.8.2-sha256sums.txt is not signed by the OpenDMTQ project, '
                          'so the server took nothing of that release.</p>', page)
            # Every other refusal the tools note, of either part: said with the tools' own sentence after what it was of
            # (ADM-175; before, it said nothing of these), the sentence as the tools word it, in both languages.
            from markupsafe import escape
            from opendmtq_tools import client_updates, signing
            made = {}
            # The sentences the tools' own code words them with, each from a file that makes it say one.
            for fn in (lambda: signing.read_sums("garbage"),
                       lambda: signing.read_sums("%s  a\n%s  a\n" % ("0" * 64, "0" * 64)),
                       lambda: signing.check_file({}, "opendmtq.client-0.11.0-delta.nupkg", "/dev/null"),
                       lambda: client_updates._entries({"Assets": []}, "0.11.0"),
                       lambda: client_updates._entries({"Assets": [{"Version": "0.11.0", "PackageId": "OpenDMTQ.Client",
                                                                    "Type": "Full", "FileName": "x.nupkg", "Size": 1}]}, "0.11.0")):
                with self.assertRaises(signing.Unsigned) as e:
                    fn()
                # As the page writes a value: escaped as HTML.
                made[str(e.exception)] = str(escape(str(e.exception)))
            self.assertEqual(len(made), 5)
            for sentence, shown in made.items():
                inst.write("apk/client-updates-error.txt", sentence + "\n")
                inst.write("apk/client-windows-error.txt", sentence + "\n")
                page = self.page(inst)
                self.assertIn(f'<p class="flash bad" role="status">The server did not take the PC client\'s updates: {shown}.</p>', page)
                self.assertIn(f'<p class="flash bad" role="status">The server did not take the installer for Windows: {shown}.</p>', page)
            inst.client.set_cookie("opendmtq_lang", "ko")
            page = self.page(inst)
            self.assertIn(f"서버가 PC 클라이언트 업데이트를 받지 않았습니다: {shown}.", page)
            self.assertIn(f"서버가 Windows용 설치 파일을 받지 않았습니다: {shown}.", page)
            inst.client.set_cookie("opendmtq_lang", "en")
            # A fetch that only failed (no internet) is no refusal: what was handed out stays, and nothing is said of it.
            os.remove(inst.path("apk/client-updates-error.txt"))
            inst.write("apk/client-windows-error.txt", "could not ask https://github.com for the latest release\n")
            self.assertNotIn("could not ask", self.page(inst))
            inst.write("apk/client-windows-error.txt", "could not fetch https://github.com/x: HTTP Error 502: Bad Gateway\n")
            self.assertNotIn("could not fetch", self.page(inst))

    def test_the_installer_for_windows_shows_when_the_builder_kept_one(self):
        with Install() as inst:
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            # None kept yet: no line and no button, and its address answers 404.
            self.assertNotIn("/opendmtq/admin/app/windows", self.page(inst))
            self.assertEqual(inst.client.get("/opendmtq/admin/app/windows").status_code, 404)
            # A copy cut off (windows.json says another size) is not handed out.
            inst.write("apk/out/OpenDMTQ-Setup.exe", "MZ!")
            inst.write("apk/out/windows.json", json.dumps({"file": "OpenDMTQ-Setup.exe", "size": 4, "sha256": "0", "version": "0.8.0",
                                                           "copied_at": "2026-11-09T08:01:00"}))
            self.assertNotIn("/opendmtq/admin/app/windows", self.page(inst))
            self.assertEqual(inst.client.get("/opendmtq/admin/app/windows").status_code, 404)
            # The builder's: the line, the button, and the installer set up for this server.
            inst.write("apk/out/windows.json", json.dumps({"file": "OpenDMTQ-Setup.exe", "size": 3, "sha256": "0", "version": "0.8.0",
                                                           "copied_at": "2026-11-09T08:01:00"}))
            page = self.page(inst)
            self.assertIn("The site also offers the installer for Windows, set up for this server", page)
            self.assertIn("/opendmtq/admin/app/windows", page)
            r = inst.client.get("/opendmtq/admin/app/windows")
            self.assertEqual((r.status_code, r.mimetype), (200, "application/vnd.microsoft.portable-executable"))
            self.assertTrue(r.data.startswith(b"MZ!") and r.data.endswith(b"OPENDMTQ-PRESET1"))
            # Under a name that says what it is and which server it is for, and as long as it is.
            self.assertIn('filename="opendmtq-pc-client-', r.headers["Content-Disposition"])
            self.assertIn("-windows-x64-setup-", r.headers["Content-Disposition"])
            self.assertEqual(int(r.headers["Content-Length"]), len(r.data))
            # A broken download goes on where it stopped here too, as through the API (one function: apps.send_download).
            part = inst.client.get("/opendmtq/admin/app/windows", headers={"Range": "bytes=1-2", "If-Range": r.headers["ETag"]})
            self.assertEqual((part.status_code, part.headers["Content-Range"], part.data), (206, f"bytes 1-2/{len(r.data)}", b"Z!"))

    def test_over_https_the_installer_carries_the_address_with_its_port_and_the_servers_own_authority(self):
        ca = "-----BEGIN CERTIFICATE-----\nMIIBmadeup/+=\n-----END CERTIFICATE-----"
        with Install() as inst, tempfile.TemporaryDirectory() as https:
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            inst.write("apk/out/OpenDMTQ-Setup.exe", "MZ!")
            inst.write("apk/out/windows.json", json.dumps({"file": "OpenDMTQ-Setup.exe", "size": 3, "sha256": "0", "version": "0.8.0",
                                                           "copied_at": "2026-11-09T08:01:00"}))
            with open(os.path.join(https, "ca.crt"), "w", encoding="utf-8") as f:
                f.write(ca + "\n")
            # An internet address on port 80 whose server has HTTPS of its own.
            with mock.patch.object(admin.core, "PUBLIC_HOST", "game.example.net"), \
                    mock.patch.object(admin.core, "server_health", lambda fresh=False: {"ok": True, "https": True}), \
                    mock.patch.dict(os.environ, {"OPENDMTQ_HTTPS": https}):
                inst.sign_in()
                r = inst.client.get("/opendmtq/admin/app/windows")
                details = json.loads(r.data[3:-20].decode())
                self.assertEqual(details, {"version": 1, "url": "https://game.example.net:80", "name": "game.example.net", "ca": ca})
            # Over plain HTTP the authority stays out: there is nothing for it to vouch for.
            with mock.patch.object(admin.core, "PUBLIC_HOST", "game.example.net"), \
                    mock.patch.object(admin.core, "server_health", lambda fresh=False: {"ok": True, "https": False}), \
                    mock.patch.dict(os.environ, {"OPENDMTQ_HTTPS": https}):
                r = inst.client.get("/opendmtq/admin/app/windows")
                self.assertEqual(json.loads(r.data[3:-20].decode()), {"version": 1, "url": "http://game.example.net",
                                                                      "name": "game.example.net"})

    def test_the_icon_shows_only_when_the_builder_kept_one_and_only_signed_in(self):
        with Install() as inst:
            self.build(inst, "OpenDMTQ-new.apk", HOST, "2026-11-01T08:00:00", offered=True)
            self.assertNotIn("/opendmtq/admin/app/icon.png", self.page(inst))
            self.assertEqual(inst.client.get("/opendmtq/admin/app/icon.png").status_code, 404)
            inst.write("apk/out/app-icon.png", "png")
            self.assertIn("/opendmtq/admin/app/icon.png", self.page(inst))
            r = inst.client.get("/opendmtq/admin/app/icon.png")
            self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
            # Signed out, it is one more admin page: the sign-in first.
            inst.client.post("/opendmtq/admin/logout", data={"csrf": self.csrf(inst)})
            self.assertNotEqual(inst.client.get("/opendmtq/admin/app/icon.png").status_code, 200)

    @staticmethod
    def csrf(inst):
        with inst.client.session_transaction("/opendmtq/admin/") as session:
            return session["csrf"]


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SiteCopiesTest(unittest.TestCase):
    """The admin pages' own port links the public site's stylesheet; the game server serves it."""

    def test_the_last_copy_serves_while_the_server_is_down(self):
        with Install() as inst:
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"body { color: red }")):
                self.assertEqual(inst.client.get("/opendmtq/style.css").get_data(), b"body { color: red }")
            # A restart of this service forgets the copy in memory; the one on disk remains.
            admin.assets._css.clear()
            down = urllib.error.URLError("server is down")
            with mock.patch("urllib.request.urlopen", side_effect=down):
                self.assertEqual(inst.client.get("/opendmtq/style.css").get_data(), b"body { color: red }")

    def test_the_site_is_asked_by_the_pages_own_name(self):
        # Not as Python's urllib, which the Requests log counted as a script or a bot.
        with Install() as inst:
            admin.assets._css.clear()
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"body {}")) as asked:
                inst.client.get("/opendmtq/style.css")
            sent = asked.call_args.args[0]
            self.assertEqual(sent.get_header("User-agent"), "opendmtq-admin")
            self.assertEqual(admin.insights.device_of(sent.get_header("User-agent")), "Admin pages")

    def test_a_browser_that_has_the_copy_gets_a_304(self):
        # After a minute these pages' own port answered with every byte again (113 KB of stylesheet and half a megabyte of
        # fonts): now a browser asks with what it has, and gets nothing back while it is the same. As the site keeps them:
        # the stylesheet asked for each time, a font (its version in its name) kept.
        with Install() as inst, mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"body { color: red }")):
            first = inst.client.get("/opendmtq/style.css")
            self.assertEqual((first.status_code, first.headers["Cache-Control"]), (200, "no-cache"))
            self.assertTrue(first.headers["ETag"] and first.headers["Last-Modified"], first.headers)
            again = inst.client.get("/opendmtq/style.css", headers={"If-None-Match": first.headers["ETag"]})
            self.assertEqual((again.status_code, again.get_data()), (304, b""))
            since = inst.client.get("/opendmtq/style.css", headers={"If-Modified-Since": first.headers["Last-Modified"]})
            self.assertEqual(since.status_code, 304)
            font = inst.client.get("/opendmtq/fonts/dmtq-text-1.woff2")
            self.assertEqual(font.headers["Cache-Control"], "max-age=31536000, immutable")
        # Other bytes from the server, a minute on (an upgrade): the whole file again.
        with Install() as inst:
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"body { color: red }")):
                tag = inst.client.get("/opendmtq/style.css").headers["ETag"]
            hit = admin.assets._css["style.css"]
            admin.assets._css["style.css"] = (hit[0] - admin.assets._CSS_TTL - 1, hit[1], hit[2])
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"body { color: blue }")):
                r = inst.client.get("/opendmtq/style.css", headers={"If-None-Match": tag})
            self.assertEqual((r.status_code, r.get_data()), (200, b"body { color: blue }"))

    def test_without_any_copy_the_own_stylesheet_serves(self):
        with Install() as inst, mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            r = inst.client.get("/opendmtq/style.css")
            self.assertEqual(r.status_code, 200)
            with open(admin.assets.FALLBACK_CSS, "rb") as f:
                self.assertEqual(r.get_data(), f.read())
            # A font has no stand-in, and nothing is written for a miss.
            self.assertEqual(inst.client.get("/opendmtq/fonts/dmtq-condensed-500.woff2").status_code, 404)
            self.assertFalse(os.path.exists(inst.path("state/admin-cache")))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LiveSwitchTest(unittest.TestCase):
    """The owner's switch: what it leaves for the phone, and the video it removes."""

    def _switch(self, inst, *flips, server=True):
        """Flip the switch of player 7 in order, with broadcasts on for the server unless the owner has chosen already (or
        server=None: no choice yet); the row afterwards."""
        # Through the data layer, as the Players page flips it (each flip one write of its own).
        with admin.core.db() as con:
            if server is not None and "on" not in admin.recordings.setting_rows(con):
                admin.recordings.write_settings(con, {"on": server})
            for on in flips:
                admin.recordings.live_set(con, 7, on)
            row = con.execute("SELECT * FROM LiveSwitch WHERE guid = 7").fetchone()
        return row

    def _stream(self, inst, **fields):
        """A stream as the live view leaves it: its window's folder, and what it notes in the database of the stream
        (its last segment's time, and when the phone ended it)."""
        folder = admin.recordings.live_folder(7)
        os.makedirs(folder, exist_ok=True)
        stream = {"ended": False, "updated": int(time.time()), **fields}
        with open(os.path.join(folder, "stream.json"), "w", encoding="utf-8") as f:
            json.dump(stream, f)
        admin_db.stream_note(inst.db, 7, stream["updated"], stream["updated"] if stream["ended"] else None)
        return folder

    def test_on_makes_a_key_and_a_notice(self):
        with Install() as inst:
            row = self._switch(inst, True)
            self.assertEqual((row["live"], row["toast"]), (1, "on"))
            self.assertEqual(len(row["token"]), 32)

    def test_each_switch_on_makes_a_new_key(self):
        with Install() as inst:
            first = self._switch(inst, True)["token"]
            self.assertNotEqual(self._switch(inst, False, True)["token"], first)

    def test_a_form_sent_twice_changes_nothing(self):
        with Install() as inst:
            first = self._switch(inst, True)["token"]
            self.assertEqual(self._switch(inst, True)["token"], first)

    def test_off_removes_the_key_and_the_video(self):
        with Install() as inst:
            self._switch(inst, True)
            folder = self._stream(inst)
            row = self._switch(inst, False)
            self.assertEqual((row["live"], row["token"]), (0, None))
            self.assertFalse(os.path.exists(folder))

    def test_every_flip_leaves_a_new_notice_with_a_new_number(self):
        # LIVE-40: on, then off before the phone looked, then on again: each flip a notice of its own, in place of the
        # one not read, numbered higher each time (the player shows a notice whose number it has not shown). Off before
        # anything was recorded: the notice that says there is no replay (LIVE-60).
        with Install() as inst:
            numbers = []
            for on, kind in ((True, "on"), (False, "off_unrecorded"), (True, "on")):
                row = self._switch(inst, on)
                self.assertEqual(row["toast"], kind)
                numbers.append(row["toast_id"])
            self.assertEqual(numbers, sorted(set(numbers)))

    def _recording(self, start, ms=4000, hidden=False, opened=False):
        """A recording of player 7 that started at `start`, as the server leaves one: closed with its length in meta.json,
        or still open with its segments listed so far; hidden from the site when asked."""
        rec = admin.recordings.rec_folder(7, start)
        os.makedirs(rec, exist_ok=True)
        with open(os.path.join(rec, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"guid": 7, "id": start, "started": start} if opened else
                      {"guid": 7, "id": start, "started": start, "ended": start + ms // 1000, "duration_ms": ms, "size": 5, "songs": []}, f)
        if opened:
            open(os.path.join(rec, ".open"), "w").close()
            with open(os.path.join(rec, "segs.log"), "w", encoding="utf-8") as f:
                f.write("".join(f"{n} 2000 0 1880\n" for n in range(ms // 2000)))
        if hidden:
            open(os.path.join(rec, ".hidden"), "w").close()
        return rec

    def test_off_says_where_the_replay_is_only_when_there_is_one(self):
        # LIVE-60: switched off with a recording of this broadcast (since the switch went on), closed or still open, the
        # notice says where to watch the replay ("off"); with none, or only a recording from before the switch went on, an
        # empty one, or one the owner hid, it says there is no replay ("off_unrecorded"; before, it said "Watch the replay"
        # whatever was recorded).
        cases = (("nothing recorded", None, "off_unrecorded"),
                 ("a closed recording of it", {}, "off"),
                 ("an open recording of it", {"opened": True}, "off"),
                 ("only an older recording", {"before": True}, "off_unrecorded"),
                 ("a recording with nothing in it", {"opened": True, "ms": 0}, "off_unrecorded"),
                 ("a hidden recording", {"hidden": True}, "off_unrecorded"))
        for what, recording, kind in cases:
            with self.subTest(what), Install() as inst:
                on = self._switch(inst, True)
                if recording is not None:
                    before = recording.pop("before", False)
                    self._recording(on["changed_at"] - 600 if before else on["changed_at"] + 1, **recording)
                self.assertEqual(self._switch(inst, False)["toast"], kind)

    def test_off_with_broadcasts_off_for_the_server_is_held_whatever_was_recorded(self):
        # LIVE-61: the switch off while the server's broadcasts are off speaks of the server's switch, recorded or not.
        with Install() as inst:
            on = self._switch(inst, True)
            self._recording(on["changed_at"] + 1)
            with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
                admin.recordings.write_settings(con, {"on": False})
            self.assertEqual(self._switch(inst, False)["toast"], "held")

    def test_a_flip_with_broadcasts_off_for_the_server_says_so(self):
        # LIVE-41: with the server's broadcasts off, a player's switch flipped still tells them, in words that say it
        # waits for the server ("wait") or stays off then ("held").
        with Install() as inst:
            with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
                admin.recordings.write_settings(con, {"on": False})
            self.assertEqual(self._switch(inst, True)["toast"], "wait")
            self.assertEqual(self._switch(inst, False)["toast"], "held")

    def test_a_switch_before_any_look_never_turns_broadcasts_on(self):
        # LIVE-42: the first decision comes before the switch counts: a new server stays off, and the player hears "wait".
        with Install() as inst:
            self.assertEqual(self._switch(inst, True, server=None)["toast"], "wait")
            self.assertFalse(admin.recordings.live_settings()["on"])

    def test_an_older_table_gets_the_number(self):
        # LIVE-43: a database from 0.10.0 (no toast_id) gets the column from the server's start (its runner, which the admin
        # service runs at its start too), and its first flip numbers its notice.
        with Install(database=False) as inst:
            old_game_database(inst.db, [])
            with sqlite3.connect(inst.db) as con:
                con.execute("CREATE TABLE LiveSwitch (guid INTEGER PRIMARY KEY, live INTEGER NOT NULL DEFAULT 0, token TEXT, "
                            "toast TEXT, changed_at INTEGER, playing INTEGER NOT NULL DEFAULT 0, pattern_id INTEGER, play_at INTEGER)")
                con.execute("INSERT INTO LiveSwitch (guid, live, toast) VALUES (7, 0, '')")
            admin_db.migrate(inst.db)
            self.assertEqual(self._switch(inst, True)["toast_id"], 1)

    def test_streaming_only_while_uploads_arrive(self):
        with Install() as inst:
            self.assertFalse(admin.recordings.live_streaming(7))
            self._stream(inst)
            self.assertTrue(admin.recordings.live_streaming(7))
            self._stream(inst, ended=True)
            self.assertFalse(admin.recordings.live_streaming(7))
            self._stream(inst, updated=int(time.time()) - admin.recordings.LIVE_LISTED - 1)
            self.assertFalse(admin.recordings.live_streaming(7))

    def test_a_database_without_the_table_has_nobody_live(self):
        with Install() as inst:
            con = sqlite3.connect(inst.path("state/dmtq.db3"))
            self.assertEqual(admin.recordings.live_rows(con), {})
            con.close()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class BroadcastsTest(unittest.TestCase):
    """The server's broadcasts on the Broadcasts page: off until turned on, what turning them on and off does to the
    players' switches, their notices, the live windows and the recordings, and the settings the phones are asked for."""

    def _token(self, inst):
        inst.sign_in()
        # As a browser gets it: from a page's form.
        page = inst.client.get("/opendmtq/admin/recordings").get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    def _switched_on(self, inst, *guids):
        """Players switched on, as the Players page leaves them."""
        with admin.core.db() as con:
            for guid in guids:
                admin.recordings.live_set(con, guid, True)

    def _settings(self, **values):
        """Broadcast settings as the owner left them (rows of LiveSetting), in a database made for it when there is none."""
        with sqlite3.connect(admin.core.DB) as con:
            admin.recordings.write_settings(con, values)

    def _settings_off(self):
        """Broadcasts off as the owner left them."""
        self._settings(on=False)

    def _rows(self):
        """The settings' rows as they are in the database."""
        with sqlite3.connect(admin.core.DB) as con:
            return dict(con.execute("SELECT name, value FROM LiveSetting").fetchall())

    def _toasts(self, inst):
        """Each player's notice waiting for the phone."""
        with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
            return dict(con.execute("SELECT guid, toast FROM LiveSwitch ORDER BY guid").fetchall())

    def _numbers(self, inst):
        """Each player's notice's number."""
        with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
            return dict(con.execute("SELECT guid, toast_id FROM LiveSwitch ORDER BY guid").fetchall())

    def test_off_until_turned_on_and_the_page_says_so(self):
        with Install() as inst:
            self.assertEqual(admin.recordings.live_settings(), {"on": False, "new_players": False, "quality": "standard"})
            self._token(inst)
            page = inst.client.get("/opendmtq/admin/recordings").get_data(as_text=True)
            self.assertIn("Broadcasts are off", page)
            self.assertIn('value="broadcasts-on"', page)
            # Every quality with what it costs, the one in use chosen.
            self.assertEqual(len(re.findall(r'name="quality"', page)), 4)
            self.assertIn('value="standard" checked', page)

    def test_live_default_on_is_what_new_players_start_with_until_the_owner_chooses(self):
        with Install(), mock.patch.dict(os.environ, {"LIVE_DEFAULT": "on"}):
            old_game_database(admin.core.DB, [])
            self.assertTrue(admin.recordings.live_settings()["new_players"])
            # The first look writes whether broadcasts are on, not what new players start with.
            self.assertEqual(self._rows(), {"on": "1"})
            # The owner's choice comes first once made.
            self._settings(new_players=False)
            self.assertFalse(admin.recordings.live_settings()["new_players"])

    def test_a_server_from_before_the_switch_stays_on_when_it_broadcast(self):
        with Install() as inst:
            # A player switched on before the switch existed (a row as an older server left it): on, and written down in the
            # database.
            with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
                con.execute("INSERT INTO LiveSwitch (guid, live, token, toast) VALUES (7, 1, 'k', '')")
            self.assertTrue(admin.recordings.live_settings()["on"])
            self.assertEqual(self._rows(), {"on": "1"})
        with Install() as inst:
            # Nobody switched on, no LIVE_DEFAULT: a new server, off; a player switched on later leaves it off.
            old_game_database(admin.core.DB, [])
            self.assertFalse(admin.recordings.live_settings()["on"])
            self._switched_on(inst, 7)
            self.assertFalse(admin.recordings.live_settings()["on"])
        with Install(), mock.patch.dict(os.environ, {"LIVE_DEFAULT": "on"}):
            # LIVE_DEFAULT=on is a server that broadcast too.
            old_game_database(admin.core.DB, [])
            self.assertTrue(admin.recordings.live_settings()["on"])
        with Install(database=False):
            # No database yet (before the server's first start): off, and nothing made.
            self.assertFalse(admin.recordings.live_settings()["on"])
            self.assertFalse(os.path.exists(admin.core.DB))

    def test_turning_on_tells_those_switched_on_and_off_takes_every_window_down(self):
        with Install() as inst:
            # The owner's settings exist and say off (a server from before the switch would be on with players on).
            self._settings_off()
            self._switched_on(inst, 7, 8)
            csrf = self._token(inst)
            r = inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "broadcasts-on"}, follow_redirects=True)
            self.assertIn("Broadcasts are on.", r.get_data(as_text=True))
            self.assertTrue(admin.recordings.live_settings()["on"])
            # Each player switched on is told, once, between songs.
            self.assertEqual(self._toasts(inst), {7: "on", 8: "on"})
            numbers = self._numbers(inst)
            # A live window and a recording running when broadcasts go off: the window goes, the recording is closed.
            folder = admin.recordings.live_folder(7)
            os.makedirs(folder, exist_ok=True)
            # Player 7 on air now: an upload a moment ago, not ended (as the live view notes it in the database).
            with open(os.path.join(folder, "stream.json"), "w", encoding="utf-8") as f:
                json.dump({"ended": False, "updated": time.time()}, f)
            admin_db.stream_note(inst.db, 7, time.time())
            rec = admin.recordings.rec_folder(7, 1800000000)
            os.makedirs(rec)
            open(os.path.join(rec, ".open"), "w", encoding="utf-8").close()
            r = inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "broadcasts-off"}, follow_redirects=True)
            self.assertIn("Broadcasts are off.", r.get_data(as_text=True))
            self.assertFalse(admin.recordings.live_settings()["on"])
            self.assertFalse(os.path.exists(folder))
            self.assertTrue(os.path.exists(os.path.join(rec, ".close-now")))
            # LIVE-44: every player switched on hears that their broadcast ended and that broadcasts are off for now, on air
            # or not (before: only the one on air), each with a new number; the switches stay.
            self.assertEqual(self._toasts(inst), {7: "end", 8: "end"})
            self.assertTrue(all(self._numbers(inst)[g] > numbers[g] for g in (7, 8)))
            # And on again: a new "on" for both, whatever they had not read.
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "broadcasts-on"})
            self.assertEqual(self._toasts(inst), {7: "on", 8: "on"})
            with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM LiveSwitch WHERE live = 1").fetchone()[0], 2)

    def test_the_settings_form_saves_both_and_refuses_a_quality_there_is_not(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            csrf = self._token(inst)
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "settings", "new_players": "on", "quality": "sharp"})
            self.assertEqual(admin.recordings.live_settings(), {"on": False, "new_players": True, "quality": "sharp"})
            r = inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "settings", "new_players": "off", "quality": "ultra"},
                                 follow_redirects=True)
            self.assertIn("No such quality.", r.get_data(as_text=True))
            self.assertEqual(admin.recordings.live_settings(), {"on": False, "new_players": True, "quality": "sharp"})
            # The change in the log of changes, in words, with what it set, in the page's words for it.
            page = inst.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Changed the broadcast settings", page)
            self.assertIn("New players: Start on; quality: Sharp", page)

    def test_the_players_page_and_the_status_page_say_when_broadcasts_are_off(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            member_rows(admin.core.DB, [(7, "Sena", "phone-a")])
            self._settings_off()
            self._switched_on(inst, 7)
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/players").get_data(as_text=True)
            self.assertIn("Broadcasts are off for the whole server", page)
            self.assertIn("On · server off", page)
            # LIVE-45: how the two switches go together, and what new players start with, said on the Players page.
            self.assertIn("while their switch below and the server's broadcasts are both on. New players start off", page)
            dash = inst.client.get("/opendmtq/admin/").get_data(as_text=True)
            self.assertIn("Broadcasts are off", dash)
            self._settings(on=True)
            page = inst.client.get("/opendmtq/admin/players").get_data(as_text=True)
            self.assertNotIn("Broadcasts are off for the whole server", page)
            self.assertIn("Waiting", page)

    def test_new_players_starting_on_leaves_everyone_there_as_they_are(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            member_rows(admin.core.DB, [(7, "Sena", "phone-a"), (8, "Yuna", "phone-b"), (9, "Check", admin.core.CHECK_UDID)])
            self._settings_off()
            # Player 8 has a row from song tracking only (no choice of the owner): as untouched as player 7.
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("INSERT INTO LiveSwitch (guid, playing) VALUES (8, 0)")
            csrf = self._token(inst)
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "settings", "new_players": "on", "quality": "standard"})
            self.assertTrue(admin.recordings.live_settings()["new_players"])
            # Both count as chosen for now, off: the server switches on only those who come after. The check account
            # is no player.
            with sqlite3.connect(admin.core.DB) as con:
                rows = con.execute("SELECT guid, live, changed_at IS NOT NULL FROM LiveSwitch ORDER BY guid").fetchall()
            self.assertEqual(rows, [(7, 0, 1), (8, 0, 1)])
            # The same form again changes nobody's time: only the turn to "start on" marks them.
            with sqlite3.connect(admin.core.DB) as con:
                before = con.execute("SELECT guid, changed_at FROM LiveSwitch ORDER BY guid").fetchall()
            member_rows(admin.core.DB, [(10, "New", "phone-c")])
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "settings", "new_players": "on", "quality": "sharp"})
            with sqlite3.connect(admin.core.DB) as con:
                self.assertEqual(con.execute("SELECT guid, changed_at FROM LiveSwitch ORDER BY guid").fetchall(), before)

    def test_the_qualities_are_the_servers(self):
        # LIVE_QUALITY in server/portal/live_lib.php, which serves them to the phones: the same names and numbers.
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "server", "portal", "live_lib.php"), encoding="utf-8") as f:
            php = f.read()
        found = {m.group(1): {"height": int(m.group(2)), "fps": int(m.group(3)), "bitrate": int(m.group(4))}
                 for m in re.finditer(r"'(\w+)' => \['height' => (\d+), 'fps' => (\d+), 'bitrate' => (\d+)\]", php)}
        self.assertEqual(found, admin.recordings.LIVE_PRESETS)
        self.assertIn("const LIVE_QUALITY_DEFAULT = '%s';" % admin.recordings.QUALITY_DEFAULT, php)
        # A segment's length, which the API gives with each quality.
        self.assertIn("const LIVE_SEGMENT = %d;" % admin.recordings.SEGMENT, php)
        # The sound beside each, which what an hour takes is counted with: the devices' own rule.
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "arm32", "src", "live_sound.h"), encoding="utf-8") as f:
            least, high, low = map(int, re.search(r"sound_bitrate\(int picture_bitrate\) \{ return picture_bitrate >= (\d+) \? (\d+) : (\d+); \}", f.read()).groups())
        for key, q in admin.recordings.LIVE_PRESETS.items():
            self.assertEqual(admin.recordings.audio_bitrate(key), high if q["bitrate"] >= least else low, key)
        # Within what the phones' encoders take (arm32/src/live.cpp clamps to these).
        for q in admin.recordings.LIVE_PRESETS.values():
            self.assertTrue(5 <= q["fps"] <= 60 and 144 <= q["height"] <= 1080 and 100000 <= q["bitrate"] <= 20000000, q)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class RecordingsTest(unittest.TestCase):
    """What the admin does to recordings. The server closes them and keeps the limits (tests/live)."""

    def _rec(self, guid=7, rid=1800000000, opened=False):
        """A recording's folder as the server leaves it."""
        rec = admin.recordings.rec_folder(guid, rid)
        os.makedirs(rec)
        files = (("0.ts", "aa"), ("1.ts", "bbb"), ("index.m3u8", "#EXTM3U\n#EXTINF:2.000,\n0.ts\n#EXTINF:2.000,\n1.ts\n"),
                 ("meta.json", json.dumps({"started": rid, "ended": rid + 4, "duration_ms": 4000, "size": 5, "songs": []})))
        for name, text in files:
            with open(os.path.join(rec, name), "w", encoding="utf-8") as f:
                f.write(text)
        if opened:
            open(os.path.join(rec, ".open"), "w", encoding="utf-8").close()
            with open(os.path.join(rec, "segs.log"), "w", encoding="utf-8") as f:
                f.write("0 2000 0 2\n1 2500 0 3\n")
        return rec

    def _token(self, inst):
        inst.sign_in()
        # As a browser gets it: from a page's form.
        page = inst.client.get("/opendmtq/admin/recordings").get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    def test_limits_default_and_save(self):
        with Install():
            self.assertEqual(admin.recordings.rec_limits(), {"cap_gb": 20, "days": 30})
            admin.recordings.rec_save_limits(5.5, 7)
            self.assertEqual(admin.recordings.rec_limits(), {"cap_gb": 5.5, "days": 7})

    def test_nonsense_limits_are_refused(self):
        with Install() as inst:
            csrf = self._token(inst)
            for cap, days in (("-1", "30"), ("x", "30"), ("1", "0"), ("1", "1.5")):
                inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "limits", "cap_gb": cap, "days": days})
                self.assertEqual(admin.recordings.rec_limits(), {"cap_gb": 20, "days": 30})

    def test_a_recording_with_no_song_says_the_sites_words(self):
        # A broadcast with no song in it yet, or ended before one: the site's words for it, in both languages, not a dash
        # with nothing said (ADM-243).
        with Install() as inst:
            self._rec(7, 1800000000)
            self._rec(7, 1800000200, opened=True)
            inst.sign_in()
            for lang, words in (("en", "Choosing a song"), ("ko", "곡 고르는 중")):
                inst.client.set_cookie("opendmtq_lang", lang)
                page = inst.client.get("/opendmtq/admin/recordings").get_data(as_text=True)
                cells = re.findall(r'class="rec-songs">([^<]*)<', page)
                self.assertEqual(cells, [words, words], lang)

    def test_an_open_recording_counts_from_its_list_and_stays_when_deleted(self):
        with Install():
            rec = self._rec(opened=True)
            item = admin.recordings.rec_all()[0]
            self.assertEqual((item["open"], item["duration_ms"], item["size"]), (True, 4500, 5))
            self.assertFalse(admin.recordings.rec_remove(7, 1800000000))
            self.assertTrue(os.path.isdir(rec))

    def test_one_recording_and_one_players_are_read_on_their_own(self):
        with Install():
            self._rec(7, 1800000000)
            self._rec(7, 1800000200, opened=True)
            self._rec(8, 1800000100)
            # What the server never makes: a player's number with a leading zero, a file in place of a recording, and
            # the limits beside the players.
            os.makedirs(os.path.join(admin.recordings.rec_root(), "07", "1800000300"))
            with open(os.path.join(admin.recordings.rec_root(), "7", "1800000400"), "w", encoding="utf-8") as f:
                f.write("not a recording")
            admin.recordings.rec_save_limits(20, 30)
            every = admin.recordings.rec_all()
            # Newest first across the players, and the three recordings only.
            self.assertEqual([(r["guid"], r["id"]) for r in every], [(7, 1800000200), (8, 1800000100), (7, 1800000000)])
            # Each one read alone is what the whole list has for it, the open one's figures from its segments too.
            for r in every:
                self.assertEqual(admin.recordings.rec_item(r["guid"], r["id"]), r)
            # A player's own, in the same order.
            self.assertEqual(admin.recordings.rec_player(7), [r for r in every if r["guid"] == 7])
            # Nothing where there is no recording: none of that number, a file, a player without any.
            self.assertIsNone(admin.recordings.rec_item(7, 1))
            self.assertIsNone(admin.recordings.rec_item(7, 1800000400))
            self.assertEqual(admin.recordings.rec_player(9), [])

    def test_switching_a_player_off_reads_their_recordings_only(self):
        # The switch is flipped inside a write to the database, which the game's saves wait for: nobody else's
        # recordings are read meanwhile.
        with Install() as inst:
            mine = self._rec(7, 1800000000, opened=True)
            theirs = self._rec(8, 1800000100, opened=True)
            with admin.core.db() as con:
                admin.recordings.live_set(con, 7, True)
                with mock.patch.object(admin.recordings, "rec_all", side_effect=AssertionError("every recording was read")):
                    admin.recordings.live_set(con, 7, False)
            # Theirs is asked to close; the other player's, still on air, is not.
            self.assertTrue(os.path.exists(os.path.join(mine, ".close-now")))
            self.assertFalse(os.path.exists(os.path.join(theirs, ".close-now")))

    def test_delete_all_is_the_shared_action(self):
        # The page's "Delete all" and the API's {"player": n} are one function (the API's side: test_api.py).
        with Install() as inst:
            self._rec(7, 1800000000)
            self._rec(7, 1800000200, opened=True)
            self._rec(8, 1800000100)
            csrf = self._token(inst)
            with mock.patch.object(admin.recordings, "rec_delete_player", wraps=admin.recordings.rec_delete_player) as action:
                page = inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "delete-player 7"},
                                        follow_redirects=True).get_data(as_text=True)
                # A number the server would not make names nobody, and does not reach it.
                inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "delete-player 07"})
            action.assert_called_once_with(7)
            # The closed one went, the one being made stayed, and the page says both.
            self.assertEqual([(r["guid"], r["id"]) for r in admin.recordings.rec_all()], [(7, 1800000200), (8, 1800000100)])
            self.assertIn("Recordings deleted: 1.", page)
            self.assertIn("1 still recording, kept.", page)

    def test_switching_off_keeps_the_recording_and_asks_to_close_it(self):
        with Install() as inst:
            with admin.core.db() as con:
                admin.recordings.live_set(con, 7, True)
                rec = self._rec(opened=True)
                admin.recordings.live_set(con, 7, False)
            self.assertTrue(os.path.exists(os.path.join(rec, ".close-now")))
            self.assertTrue(os.path.exists(os.path.join(rec, "0.ts")))

    def test_download_is_the_segments_in_order(self):
        with Install() as inst:
            self._rec()
            inst.sign_in()
            r = inst.client.get("/opendmtq/admin/recordings/7/1800000000/download")
            self.assertEqual(r.get_data(), b"aabbb")
            self.assertEqual(r.headers["Content-Length"], "5")
            self.assertIn("opendmtq-recording-player7-", r.headers["Content-Disposition"])

    def test_only_media_comes_out_and_only_signed_in(self):
        with Install() as inst:
            self._rec()
            self.assertEqual(inst.client.get("/opendmtq/admin/recordings/7/1800000000/0.ts").status_code, 302)
            self.assertEqual(inst.client.get("/opendmtq/admin/recordings/7/1800000000/download").status_code, 302)
            inst.sign_in()
            self.assertEqual(inst.client.get("/opendmtq/admin/recordings/7/1800000000/0.ts").status_code, 200)
            for name in ("meta.json", "segs.log", ".open", "..%2f..%2f..%2fdmtq.db3"):
                self.assertEqual(inst.client.get(f"/opendmtq/admin/recordings/7/1800000000/{name}").status_code, 404, name)

    def test_hide_show_delete_and_junk_names(self):
        with Install() as inst:
            rec = self._rec()
            self._rec(rid=1800000100)
            csrf = self._token(inst)

            def post(**fields):
                return inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, **fields})

            post(action="hide 7/1800000000")
            self.assertTrue(os.path.exists(os.path.join(rec, ".hidden")))
            post(action="show 7/1800000000")
            self.assertFalse(os.path.exists(os.path.join(rec, ".hidden")))
            post(action="delete ../../dmtq")
            post(action="delete", sel=["1/2/3", "x"])
            self.assertEqual(len(admin.recordings.rec_all()), 2)
            post(action="delete", sel=["7/1800000000"])
            self.assertEqual([r["id"] for r in admin.recordings.rec_all()], [1800000100])
            post(action="delete-player 7")
            self.assertEqual(admin.recordings.rec_all(), [])
            self.assertFalse(os.path.exists(os.path.dirname(rec)))

    def test_no_token_no_change(self):
        with Install() as inst:
            self._rec()
            inst.sign_in()
            inst.client.post("/opendmtq/admin/recordings", data={"action": "delete 7/1800000000"})
            self.assertEqual(len(admin.recordings.rec_all()), 1)

    def test_the_language_is_english_until_the_switch_is_pressed(self):
        with Install() as inst:
            client = inst.client
            # A Korean browser starts in English like every other.
            self.assertIn('<html lang="en"', client.get("/opendmtq/admin/login", headers={"Accept-Language": "ko-KR,ko;q=0.9"}).get_data(as_text=True))
            r = client.get("/opendmtq/admin/lang?to=ko&next=/opendmtq/admin/login")
            self.assertEqual((r.status_code, r.headers["Location"]), (303, "/opendmtq/admin/login"))
            korean = client.get("/opendmtq/admin/login", headers={"Accept-Language": "en"}).get_data(as_text=True)
            self.assertIn('<html lang="ko"', korean)
            self.assertIn("관리자 로그인", korean)
            # Nowhere but this service, and only a language there is.
            self.assertNotIn("example", client.get("/opendmtq/admin/lang?to=ko&next=https://example.com/").headers["Location"])
            self.assertNotIn("Set-Cookie", client.get("/opendmtq/admin/lang?to=fr&next=/opendmtq/admin/login").headers)

    def test_a_page_to_go_on_to_that_no_address_has(self):
        # PAGE-341: the admin pages' sign-in and their language switch go on to a page of theirs alone. A line end in next=, or an
        # address without end, ends at the first page, where it was an error after a right password; so does one in the old
        # address. Each with the pages signed in already too.
        with Install() as inst:
            client = inst.client
            for page, at in [("/opendmtq/admin/players?q=1", "/opendmtq/admin/players?q=1"), ("/opendmtq/admin/%0aSet-Cookie:%20a=b", "/opendmtq/admin/"),
                             ("/opendmtq/admin/%0d%0a", "/opendmtq/admin/"), ("/opendmtq/admin/%e2%80%a8x", "/opendmtq/admin/"),
                             ("/opendmtq/admin/" + "a" * 1001, "/opendmtq/admin/"), ("//example.com/", "/opendmtq/admin/"), ("", "/opendmtq/admin/")]:
                with self.subTest(page[:40]):
                    self.assertEqual(client.get("/opendmtq/admin/lang?to=en&next=" + page).headers["Location"], at)
                    came = client.post("/opendmtq/admin/login?next=" + page, data={"name": "admin", "password": "pw"})
                    self.assertEqual((came.status_code, came.headers["Location"]), (302, at))
                    self.assertEqual(client.get("/opendmtq/admin/login?next=" + page).headers["Location"], at)
                    with client.session_transaction("/opendmtq/admin/") as session:
                        session.clear()
            old = client.get("/admin/%0aX?q=1")
            self.assertEqual((old.status_code, old.headers["Location"]), (308, "/opendmtq/admin/?q=1"))

    def test_the_old_address_leads_to_the_new_one(self):
        # The pages' address until 2026-11 (/admin), in bookmarks and old links: the same page at /opendmtq/admin, with its
        # query, before any sign-in (a redirect shows nothing). A form's POST stays a POST (308), and only here: the new
        # address answers as before.
        with Install() as inst:
            client = inst.client
            for old, new in (("/admin", "/opendmtq/admin/"), ("/admin/", "/opendmtq/admin/"),
                             ("/admin/players?sort=total", "/opendmtq/admin/players?sort=total"), ("/admin/login", "/opendmtq/admin/login")):
                r = client.get(old)
                self.assertEqual((r.status_code, r.headers["Location"]), (308, new), old)
            r = client.post("/admin/login", data={"name": "admin", "password": "wrong"})
            self.assertEqual((r.status_code, r.headers["Location"]), (308, "/opendmtq/admin/login"))
            self.assertEqual(client.get("/opendmtq/admin/login").status_code, 200)

    def test_every_page_answers_in_korean(self):
        with Install() as inst:
            con = sqlite3.connect(inst.path("state/dmtq.db3"))
            con.execute("INSERT INTO Member (id, guid, nickname, udid) VALUES (7, '7', 'Seven', 'x')")
            con.commit()
            con.close()
            inst.sign_in()
            inst.client.get("/opendmtq/admin/lang?to=ko")
            for path in ("/opendmtq/admin/", "/opendmtq/admin/app", "/opendmtq/admin/songs", "/opendmtq/admin/players", "/opendmtq/admin/recordings", "/opendmtq/admin/backups", "/opendmtq/admin/maintenance", "/opendmtq/admin/logs", "/opendmtq/admin/nope"):
                page = inst.client.get(path).get_data(as_text=True)
                self.assertIn('<html lang="ko"', page, path)
                self.assertIn("로그아웃", page, path)

    def test_the_app_name_is_the_address_as_set_or_server_name(self):
        with mock.patch.object(admin.core, "PUBLIC_HOST", "myhome.example.com:8790"), mock.patch.dict(os.environ, {"SERVER_NAME": ""}):
            self.assertEqual(admin.core.app_name(), "TECHNIKA Q (myhome.example.com:8790)")
        with mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10"), mock.patch.dict(os.environ, {"SERVER_NAME": ""}):
            self.assertEqual(admin.core.app_name(), "TECHNIKA Q (192.168.0.10)")
        with mock.patch.dict(os.environ, {"SERVER_NAME": " HAC "}):
            self.assertEqual(admin.core.app_name(), "TECHNIKA Q (HAC)")

    def test_a_long_app_name_breaks_only_between_whole_pieces(self):
        with mock.patch.object(admin.core, "PUBLIC_HOST", "myhome.example.com:8790"), mock.patch.dict(os.environ, {"SERVER_NAME": ""}):
            html = str(admin.core.app_name_html())
        self.assertIn("<span>myhome.</span><wbr><span>example.</span><wbr><span>com</span><wbr><span>:8790</span>", html)
        self.assertIn('class="app-name"', html)
        # A name of the operator's choosing goes in as text.
        self.assertIn("&lt;b&gt;", str(admin.core.app_name_html("TECHNIKA Q (<b>)")))

    def test_a_backup_holds_no_recording(self):
        with Install() as inst:
            self._rec()
            sqlite3.connect(inst.path("state/dmtq.db3")).close()
            name = admin.backups.make_backup("test")
            with tarfile.open(inst.path(f"backups/{name}")) as tar:
                self.assertFalse([n for n in tar.getnames() if "live" in n or n.endswith(".ts")])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OverLimitUploadTest(unittest.TestCase):
    def post_too_large(self, inst, path):
        """An upload over the limit with its token, as a browser that skips the page's check sends it."""
        inst.sign_in()
        inst.client.get(path)
        with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
            token = sess["csrf"]
        body = (b"--x\r\nContent-Disposition: form-data; name=\"csrf\"\r\n\r\n" + token.encode()
                + b"\r\n--x\r\nContent-Disposition: form-data; name=\"package\"; filename=\"a.zip\"\r\n\r\n" + bytes(4096) + b"\r\n--x--\r\n")
        stream = io.BytesIO(body)
        with mock.patch.object(admin.songs, "MAX_PACKAGE", 1024):
            response = inst.client.post(path, input_stream=stream, content_length=len(body),
                                        content_type="multipart/form-data; boundary=x")
        return response, stream

    def test_the_body_is_read_before_the_answer(self):
        # Answered with the body unread, gunicorn closes the connection while Apache is still sending
        # it, and the owner gets a 502 instead of the page that says why.
        with Install() as inst:
            response, stream = self.post_too_large(inst, "/opendmtq/admin/songs")
            self.assertEqual(response.status_code, 302)
            self.assertEqual(stream.read(), b"", "the refused body was left unread")
            # Any page shows the message; this one needs no client data.
            self.assertIn("upload limit", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))


def old_game_database(path, rows):
    """A database as an older version backed it up: no play history, no later indexes, and rows that
    two saves at one moment made twice. On a server's own database, which its start has made already (Install: every
    table of the schema), the bests go into its Play as the game saves them."""
    con = sqlite3.connect(path)
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "Member" not in have:
        con.execute("CREATE TABLE Member (id INTEGER, nickname TEXT, guid TEXT, puid TEXT, udid TEXT, code TEXT, "
                    "slot_item1 INTEGER, slot_item2 INTEGER, slot_item3 INTEGER, slot_item4 INTEGER)")
        con.execute("CREATE TABLE Play (pattern_id INTEGER, user_id INTEGER, score INTEGER, grade TEXT, "
                    "isAllCombo TEXT, isPerfectPlay TEXT, judgement INTEGER)")
    con.executemany("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class RestoreSchemaTest(unittest.TestCase):
    def restore(self, inst, rows):
        """Restores a backup of an older version's database on the admin page."""
        snap = inst.path("old.db3")
        old_game_database(snap, rows)
        with tarfile.open(inst.path("backups/opendmtq-20200101-000000-manual.tar.gz"), "w:gz") as tar:
            tar.add(snap, arcname="dmtq.db3")
        # The database being replaced, in the mode the server keeps it in.
        con = sqlite3.connect(admin.core.DB)
        con.execute("PRAGMA journal_mode = WAL")
        con.close()
        inst.sign_in()
        inst.client.get("/opendmtq/admin/backups")
        with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
            token = sess["csrf"]
        return inst.client.post("/opendmtq/admin/backups/opendmtq-20200101-000000-manual.tar.gz",
                                data={"csrf": token, "action": "restore"})

    def test_the_broadcast_settings_stay_as_they_are_today(self):
        # A backup made while broadcasts were on, at another quality: restored on the admin pages of a server in use (a
        # play of its own), the settings stay today's, as the switches do: such a restore never turns broadcasts on. A
        # server with nothing of its own yet takes the backup's (DB-164: tests/test_data_move.py).
        with Install() as inst:
            snap = inst.path("old.db3")
            old_game_database(snap, [])
            with sqlite3.connect(snap) as con:
                # The table as the release that made the backup had it.
                con.execute("CREATE TABLE IF NOT EXISTS LiveSetting (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
                admin.recordings.write_settings(con, {"on": True, "quality": "light"})
            with tarfile.open(inst.path("backups/opendmtq-20200101-000000-manual.tar.gz"), "w:gz") as tar:
                tar.add(snap, arcname="dmtq.db3")
            old_game_database(admin.core.DB, [(7, 1, 900000, "S", "N", "N", 950)])
            with sqlite3.connect(admin.core.DB) as con:
                admin.recordings.write_settings(con, {"on": False, "quality": "sharp"})
            inst.sign_in()
            inst.client.get("/opendmtq/admin/backups")
            with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
                token = sess["csrf"]
            r = inst.client.post("/opendmtq/admin/backups/opendmtq-20200101-000000-manual.tar.gz",
                                 data={"csrf": token, "action": "restore"})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(admin.recordings.live_settings(), {"on": False, "new_players": False, "quality": "sharp"})

    def test_an_older_backup_gets_what_the_server_needs(self):
        # The server keeps running, so what its start would add must not wait for a restart: plays
        # went unlogged, and duplicates stayed in every ranking's sum.
        with Install() as inst:
            self.restore(inst, [(1, 7, 100, "B", "N", "N", 800), (1, 7, 300, "A", "Y", "N", 900), (2, 7, 50, "C", "N", "N", 700)])
            con = sqlite3.connect(admin.core.DB)
            self.assertEqual(con.execute("SELECT pattern_id, score, grade, isAllCombo, judgement FROM Play ORDER BY 1").fetchall(),
                             [(1, 300, "A", "Y", 900), (2, 50, "C", "N", 700)])
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
            self.assertLessEqual({"PlayLog", "Play_one", "Play_board", "LiveSwitch", "LiveSetting", "AchievementDate"}, names)
            # The indexes a save, the home page and the rankings read from, and the rankings' change number with its
            # triggers: what the server's start makes (setup-db.php), so that the boards it keeps are worked out again.
            self.assertLessEqual({"PlayLog_clears", "Play_held", "PlayLog_records", "BoardStamp"}, names)
            self.assertEqual({f"{t}_stamp_{c}" for t in ("PlayLog", "Play", "Member") for c in ("insert", "update", "delete")},
                             {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")})
            # One row, raised by a change.
            was = con.execute("SELECT n FROM BoardStamp").fetchall()
            self.assertEqual(len(was), 1)
            con.execute("UPDATE Play SET score = score")
            self.assertGreater(con.execute("SELECT n FROM BoardStamp").fetchone()[0], was[0][0])
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            con.close()

    def test_an_older_backup_gets_the_keyboards_mark_with_every_row_by_touch(self):
        # A backup from before the keyboard's mark (the PC client's X-OpenDMTQ-Keys, which the game server's save stores on
        # the play and on the best it sets): restored while the server runs, the server's next save writes the mark, so the
        # column must be there from the restored database's first moment, as the server's start adds it. Every row of the
        # backup, two that become one included, reads as a play by touch; the indexes of the keyboard's rows are there; and a
        # change of the mark still raises the rankings' change number.
        with Install() as inst:
            snap = inst.path("old.db3")
            old_game_database(snap, [(1, 7, 100, "B", "N", "N", 800), (1, 7, 300, "A", "Y", "N", 900), (2, 7, 50, "C", "N", "N", 700)])
            # The play log as the release before made it: no column for the mark.
            with sqlite3.connect(snap) as con:
                con.execute("CREATE TABLE PlayLog (id INTEGER PRIMARY KEY, user_id INTEGER, pattern_id INTEGER, score INTEGER, "
                            "grade TEXT, judgement INTEGER, is_record INTEGER, played_at INTEGER)")
                con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (7, ?, ?, 'A', 900, 1, ?)",
                                [(1, 300, 1000), (2, 50, 2000)])
            with tarfile.open(inst.path("backups/opendmtq-20200101-000000-manual.tar.gz"), "w:gz") as tar:
                tar.add(snap, arcname="dmtq.db3")
            old_game_database(admin.core.DB, [])
            r = inst.client.post("/opendmtq/admin/backups/opendmtq-20200101-000000-manual.tar.gz",
                                 data={"csrf": page_token(inst), "action": "restore"})
            self.assertEqual(r.status_code, 302)
            con = sqlite3.connect(admin.core.DB)
            for table in ("Play", "PlayLog"):
                # The column as the server's start makes it: a whole number, never null, 0 when nothing says otherwise.
                column = [c for c in con.execute(f"PRAGMA table_info({table})") if c[1] == "keys"]
                self.assertEqual([(c[2], c[3], c[4]) for c in column], [("INTEGER", 1, "0")], table)
            self.assertEqual(con.execute("SELECT pattern_id, score, keys FROM Play ORDER BY 1").fetchall(), [(1, 300, 0), (2, 50, 0)])
            self.assertEqual(con.execute("SELECT keys FROM PlayLog ORDER BY id").fetchall(), [(0,), (0,)])
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
            self.assertLessEqual({"Play_keys", "PlayLog_keys"}, names)
            was = con.execute("SELECT n FROM BoardStamp").fetchone()[0]
            con.execute("UPDATE Play SET keys = 1 WHERE pattern_id = 2")
            self.assertEqual(con.execute("SELECT n FROM BoardStamp").fetchone()[0], was + 1)
            con.close()

    def test_a_restore_moves_the_change_number_past_the_live_ones(self):
        # The server keeps each ranking with the change number it was worked out at, and takes it while the number in the
        # database is not higher (src/ranking.php, odq_kept()). A backup's number is an older, lower one: restored as it
        # was, it let the server go on showing the boards it kept before the restore, players the backup never had
        # among them, until the number climbed past theirs.
        with Install() as inst:
            snap = inst.path("old.db3")
            old_game_database(snap, [])
            # The backup's number, made as the server makes it (with today's tables: the server's runner), low as an older
            # database's is.
            admin_db.migrate(snap)
            with sqlite3.connect(snap) as con:
                con.execute("UPDATE BoardStamp SET n = 16")
            with tarfile.open(inst.path("backups/opendmtq-20200101-000000-manual.tar.gz"), "w:gz") as tar:
                tar.add(snap, arcname="dmtq.db3")
            # The live database, further on: boards kept at numbers up to 128.
            old_game_database(admin.core.DB, [])
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("UPDATE BoardStamp SET n = 128")
            inst.sign_in()
            inst.client.get("/opendmtq/admin/backups")
            with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
                token = sess["csrf"]
            r = inst.client.post("/opendmtq/admin/backups/opendmtq-20200101-000000-manual.tar.gz",
                                 data={"csrf": token, "action": "restore"})
            self.assertEqual(r.status_code, 302)
            with sqlite3.connect(admin.core.DB) as con:
                now = con.execute("SELECT n FROM BoardStamp").fetchall()
            # One row, past every number the live database had used, by more than a restore's time of saves.
            self.assertEqual(len(now), 1)
            self.assertGreater(now[0][0], 128 + 1000)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class BackupFailureTest(unittest.TestCase):
    def test_a_failed_backup_is_said_on_the_page_and_leaves_no_archive(self):
        with Install() as inst:
            sqlite3.connect(admin.core.DB).close()
            inst.sign_in()
            inst.client.get("/opendmtq/admin/backups")
            with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
                token = sess["csrf"]
            # The disk fills while the archive is written.
            with mock.patch.object(admin.backups.tarfile.TarFile, "add", side_effect=OSError(errno.ENOSPC, "No space left on device")):
                response = inst.client.post("/opendmtq/admin/backups", data={"csrf": token, "action": "create"})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(os.listdir(admin.core.BACKUPS), [])
            self.assertIn("the disk is full", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))

    def test_a_snapshot_the_full_disk_cannot_hold_is_said_so(self):
        # The database's snapshot is made beside the backups now (ADM-220): on a full disk SQLite's own copy fails first,
        # and says so in its words, which the page takes for the disk being full (not "the server's log has the details").
        with Install(), admin.app.test_request_context():
            full = sqlite3.OperationalError("database or disk is full")
            self.assertEqual(admin.core.why(full), "the disk is full")
            with mock.patch.object(admin.backups, "make_backup", side_effect=full):
                with self.assertRaises(admin.core.Refused) as refused:
                    admin.backups.create()
            self.assertEqual(refused.exception.words, "The backup failed: the disk is full.")



@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DailyBackupsCardTest(unittest.TestCase):
    """The Backups card's row of daily backups: each place it draws says its day and size; none is drawn for a daily backup
    not made yet, and no row at all before the first (ADM-191)."""

    def places(self, page):
        """Each place of the row as its words, or None when the page has no row."""
        row = re.search(r'<ol class="bak-slots"[^>]*>(.*?)</ol>', page, re.S)
        if not row:
            return None
        return [re.sub(r"<[^>]+>", " ", li).split() for li in re.findall(r"<li[^>]*>(.*?)</li>", row.group(1), re.S)]

    def test_each_place_says_its_day_and_none_is_drawn_empty(self):
        with Install() as inst:
            inst.sign_in()
            # Daily backups on (as they are by default) and none made yet: no row, the line above says how many are kept.
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn("The latest 7 are kept.", page)
            self.assertIsNone(self.places(page))
            # A backup made by hand is no daily one: still no row.
            inst.write("backups/opendmtq-server-backup-20261116-101500-manual.tar.gz", "x" * 2048)
            self.assertIsNone(self.places(inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)))
            # Two daily ones: two places, the older first, each with its day (a backup's day is its file's, at noon here so
            # that no time zone moves it).
            for day in (17, 18):
                name = f"backups/opendmtq-server-backup-202611{day}-030000-auto.tar.gz"
                inst.write(name, "x" * 4096)
                noon = datetime.datetime(2026, 11, day, 12).timestamp()
                os.utime(inst.path(name), (noon, noon))
            places = self.places(inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))
            self.assertEqual([p[0] for p in places], ["11-17", "11-18"])
            self.assertTrue(all(len(p) >= 2 for p in places), places)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class ChangeLogPageTest(unittest.TestCase):
    """The log of what was changed in these pages: in words, under names."""

    def database(self, install):
        con = sqlite3.connect(install.path("state/dmtq.db3"))
        con.executescript("""INSERT INTO Member (id, nickname, guid, udid) VALUES (7, 'Doyun', '7', 'a');""")
        con.close()

    def test_a_known_change_in_words_and_the_player_by_name(self):
        with Install() as install:
            self.database(install)
            # A line from before lines held names: the number is looked up.
            note(install, "player_action:live-on", "7", named=False)
            install.sign_in()
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Turned broadcasting on", page)
            self.assertIn("Doyun", page)
            self.assertNotIn("player_action", page)

    def test_the_same_in_korean(self):
        with Install() as install:
            self.database(install)
            note(install, "player_action:live-off", "7")
            install.sign_in()
            install.client.set_cookie("opendmtq_lang", "ko")
            self.assertIn("방송 끔", install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True))

    def test_every_change_a_page_can_note_has_its_words(self):
        # The forms' actions in the templates, as note_changes() writes them under their pages.
        for what, key in admin.logs.CHANGE_WORDS.items():
            for lang in ("en", "ko"):
                self.assertIn(key, admin.strings.STRINGS[lang], what)
        templates = os.path.join(os.path.dirname(admin.__file__), "templates")
        pages = {"players.html": "player_action", "backups.html": "backups_page", "songs.html": "songs_page", "maintenance_card.html": "maintenance_page",
                 "recordings.html": "recordings_page"}
        for name, page in pages.items():
            with open(os.path.join(templates, name), encoding="utf-8") as f:
                # (A form that goes to the Game page's addresses is noted by what it changes: locks:save, locks:price.)
                for action in re.findall(r'name="action" value="([a-z-]+)[ "]', re.sub(r"""<form[^>]*url_for\('game_[\s\S]*?</form>""", "", f.read())):
                    # On a saved backup, its own page.
                    owner = "backup_action" if page == "backups_page" and action in ("delete", "restore", "key") else page
                    # On the Players page, the Game card's start values and a ban lifted from the list: game.py's.
                    owner = {"start": "game_settings", "unban": "player_game"}.get(action, owner) if page == "player_action" else owner
                    self.assertIn(f"{owner}:{action}", admin.logs.CHANGE_WORDS, name)

    def test_every_change_the_site_notes_has_its_words(self):
        # MY PAGE writes its own lines into the log of changes (server/portal/me_lib.php, me_note()): each of its codes has
        # words in both languages, as the pages' own do, and the Logs page reads them (ADM-125).
        portal = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "server", "portal")
        # Without the portal beside the tools (a run of the tools alone) there is nothing to read; with it, MY PAGE's
        # library must be there.
        if not os.path.isfile(os.path.join(portal, "lib.php")):
            self.skipTest("the portal is not at hand")
        codes = set()
        # MY PAGE's, and the PC client's link of an account to its PC's game player (client_lib.php client_claim).
        for name in ("me_lib.php", "client.php", "client_lib.php"):
            with open(os.path.join(portal, name), encoding="utf-8") as f:
                codes |= set(re.findall(r"me_note\('([a-z]+:[a-z-]+)'", f.read()))
        self.assertEqual(codes, {"site:password", "site:id", "site:signout", "site:claim"})
        for code in codes:
            for lang in ("en", "ko"):
                self.assertIn(admin.logs.CHANGE_WORDS[code], admin.strings.STRINGS[lang], code)
        # A line as MY PAGE writes it, read back on the Logs page in the reader's words.
        with Install() as install:
            # As MY PAGE writes one (server/portal/me_lib.php me_note: AuditLog's columns).
            admin_db.run(install.db, "INSERT INTO AuditLog (at, what, target, named, who) VALUES (?, 'site:id', 'dmtq > sena', 1, 'sena')",
                         (int(time.time()),))
            install.sign_in()
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Changed their ID on the site", page)
            self.assertIn("dmtq &gt; sena", page)

    def test_every_change_the_code_notes_has_its_words(self):
        # Every changed() call in the admin's modules, read from their source: the code it notes, or the codes a code made
        # of a value can be (that value's every case named here, where the code takes them from), each in CHANGE_WORDS
        # with words in both languages. A new call, or a new value in one, fails here until it has its words.
        # A value's cases: the actions an account's buttons and the API send (refused otherwise), a player's (players.html
        # and the API), a recording's verbs (recordings.html, act_on()), a player's currencies (game.py, refused otherwise).
        cases = {("accounts.py", "action"): admin.accounts.ACTIONS, ("players.py", "action"): ("rename", "reset", "delete", "live-on", "live-off"),
                 ("recordings.py", "verb"): ("hide", "show", "delete", "delete-player"), ("game.py", "currency"): tuple(admin.game.CURRENCIES),
                 # What is settled for a player by hand (locks.settle(), refused otherwise).
                 ("locks.py", "state"): ("open", "closed", "rule")}

        def codes(module, node):
            """The strings a code's expression can be: a string, either of two (x if ... else y), pieces added, an f-string."""
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return {node.value}
            if isinstance(node, ast.Name):
                values = cases.get((module, node.id))
                self.assertIsNotNone(values, f"{module}: which cases can {node.id} be?")
                return set(values)
            if isinstance(node, ast.IfExp):
                return codes(module, node.body) | codes(module, node.orelse)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return {a + b for a in codes(module, node.left) for b in codes(module, node.right)}
            if isinstance(node, ast.JoinedStr):
                out = {""}
                for part in node.values:
                    piece = codes(module, part) if isinstance(part, ast.Constant) else codes(module, part.value)
                    out = {a + b for a in out for b in piece}
                return out
            self.fail(f"{module}: a code the test cannot read: {ast.unparse(node)}")

        folder = os.path.dirname(admin.__file__)
        noted = set()
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "changed" and call.args:
                    noted |= codes(name, call.args[0])
        # The calls are all there: the setup's, the sign-in's and the API's too.
        self.assertGreater(len(noted), 35)
        for what in sorted(noted):
            self.assertIn(what, admin.logs.CHANGE_WORDS, what)
            for lang in ("en", "ko"):
                self.assertIn(admin.logs.CHANGE_WORDS[what], admin.strings.STRINGS[lang], what)

    def test_the_settings_and_limits_read_in_the_pages_language(self):
        # The values the Broadcasts page saves, as the line holds them, in the words the page has for them.
        with Install() as install:
            note(install, "recordings_page:settings", "on, smooth")
            note(install, "recordings_page:limits", "25 GB / 1 d")
            install.sign_in()
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("New players: Start on; quality: Smooth", page)
            self.assertIn("25 GB, 1 day", page)
            install.client.set_cookie("opendmtq_lang", "ko")
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("새 플레이어: 켜고 시작, 화질: 고프레임", page)
            self.assertIn("25 GB, 1일", page)
            self.assertNotIn("on, smooth", page)

    def test_something_unknown_stays_as_it_was_written(self):
        with Install() as install:
            note(install, "new_page:new-thing", "name")
            install.sign_in()
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("new_page:new-thing", page)
            self.assertIn("name", page)

    def test_a_target_that_is_not_a_number_does_not_stop_the_page(self):
        with Install() as install:
            self.database(install)
            note(install, "player_action:rename", "not a number")
            note(install, "songs_page:hide", "not a number")
            install.sign_in()
            self.assertEqual(install.client.get("/opendmtq/admin/logs?tab=changes").status_code, 200)

    def test_a_form_that_was_sent_is_noted_a_page_that_was_read_is_not(self):
        with Install() as install:
            install.sign_in()
            install.client.get("/opendmtq/admin/backups")
            self.assertEqual([c["what"] for c in admin_db.changes(install.db)[::-1]], ["login:ok"])
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            install.client.post("/opendmtq/admin/backups/auto", data={"csrf": csrf, "action": "on"})
            self.assertEqual([c["what"] for c in admin_db.changes(install.db)[::-1]], ["backups_auto:on", "login:ok"])

    def test_what_did_not_happen_is_not_noted(self):
        with Install() as install:
            self.database(install)
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            def noted():
                return [c["what"] for c in admin_db.changes(install.db)[::-1] if not c["what"].startswith("log")]
            # A form from a page that has gone stale, a player or a backup that is not there, a file that is no backup.
            install.client.post("/opendmtq/admin/players/7", data={"csrf": "stale", "action": "delete", "seen": "x"})
            install.client.post("/opendmtq/admin/players/99", data={"csrf": csrf, "action": "delete", "seen": "x"})
            install.client.post("/opendmtq/admin/backups/nothing.tar.gz", data={"csrf": csrf, "action": "restore"})
            install.client.post("/opendmtq/admin/backups", data={"csrf": csrf, "action": "upload", "file": (io.BytesIO(b"no"), "x.tar.gz")}, content_type="multipart/form-data")
            # The same name again, and a song package that is none.
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                seen = admin.players.player_seen(con, 7)
            install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "rename", "name": "Doyun", "seen": seen})
            install.client.post("/opendmtq/admin/songs", data={"csrf": csrf, "action": "upload", "package": (io.BytesIO(b"no"), "x.zip")}, content_type="multipart/form-data")
            self.assertEqual(noted(), [])

    def test_a_rename_keeps_both_names_after_the_next_one(self):
        with Install() as install:
            self.database(install)
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                seen = admin.players.player_seen(con, 7)
            install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "rename", "name": "Riku", "seen": seen})
            install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "rename", "name": "Sena", "seen": seen})
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Doyun → Riku", page)
            self.assertIn("Riku → Sena", page)

    def test_a_sign_in_and_a_failed_one_are_noted(self):
        with Install() as install:
            install.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "wrong"})
            install.sign_in()
            page = install.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Failed sign-in", page)
            self.assertIn("Signed in", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class InviteTest(unittest.TestCase):
    @staticmethod
    def message(install, name, **get):
        """The message to send with a new account, as the Accounts page shows it right after making it."""
        if not os.path.exists(admin.core.DB):
            old_game_database(admin.core.DB, [])
        csrf = page_token(install)
        install.client.post("/opendmtq/admin/accounts", data={"csrf": csrf, "action": "create", "name": name, "password": "", "note": ""}, **get)
        return install.client.get("/opendmtq/admin/accounts", **get).get_data(as_text=True)

    def test_the_message_has_the_address_friends_use_wherever_the_page_was_opened(self):
        with Install() as install:
            install.sign_in()
            # On the server PC by its own port, and through the server.
            for name, headers in (("friend1", {}), ("friend2", {"X-Forwarded-Host": HOST})):
                page = self.message(install, name, base_url="http://localhost:8791", headers=headers)
                self.assertIn(f"download the app (.apk): http://{HOST}/opendmtq/download.php", page, headers)
                self.assertIn(f"ID: {name}", page)
                self.assertNotIn("(.apk): http://localhost", page)
                self.assertNotIn("(.apk): /opendmtq", page)

    def test_the_message_names_the_server_and_the_pc_installer_when_the_site_has_it(self):
        # The server by the name its app has on the phone (SERVER_NAME, else the address), and the installer for Windows
        # on the same page once the site hands one out (windows.json beside it, at its size), in both languages; none
        # where none can be had (nothing at hand, and the last fetch of the release's failed within the day).
        with Install() as install, mock.patch.dict(os.environ, {"SERVER_NAME": "Living Room"}), \
                mock.patch.object(admin.apps.windows_client, "HERE", install.path("program")):
            install.write("apk/" + admin.apps.windows_client.FAILED, "no way out\n")
            install.sign_in()
            page = html.unescape(self.message(install, "friend1"))
            self.assertIn("TECHNIKA Q (Living Room), an OpenDMTQ server\nSign in", page)
            self.assertIn("For Android phones and tablets.</textarea>", page)
            self.assertNotIn("Windows", page.split('id="account-message"')[1].split("</textarea>")[0])
            out = os.path.join(admin.core.APK, "out")
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "OpenDMTQ-Setup.exe"), "wb") as f:
                f.write(b"MZ" + b"\0" * 98)
            with open(os.path.join(out, "windows.json"), "w", encoding="utf-8") as f:
                json.dump({"file": "OpenDMTQ-Setup.exe", "size": 100, "sha256": "0", "version": "0.9.6"}, f)
            page = html.unescape(self.message(install, "friend2"))
            self.assertIn("For Android phones and tablets.\nOn a Windows PC: the same page, Download the installer (.exe).", page)
            install.client.set_cookie("opendmtq_lang", "ko")
            page = html.unescape(self.message(install, "friend3"))
            self.assertIn("TECHNIKA Q (Living Room), OpenDMTQ 서버", page)
            self.assertIn("Android 휴대폰과 태블릿용입니다.\nWindows PC: 같은 페이지의 설치 파일(.exe) 다운로드", page)
            self.assertNotIn("전용", page)

    def test_the_setups_players_come_before_the_app_and_their_message_names_the_installer_it_will_have(self):
        # The setup makes the players' accounts before it builds the app: on a Windows bundle (the installer beside its
        # code) and on a host install (the build fetches the release's), the message names the installer the site will
        # hand out (ADM-227; before, named only once data/apk/out held it, so that the setup's messages had no PC line).
        windows_line = "For Android phones and tablets.\nOn a Windows PC: the same page, Download the installer (.exe)."
        for case in ("beside the code", "fetched by the build"):
            with Install() as install, mock.patch.object(admin.apps.windows_client, "HERE", install.path("program")):
                if case == "beside the code":
                    os.makedirs(install.path("program"))
                    with open(install.path("program/OpenDMTQ-Setup.exe"), "wb") as f:
                        f.write(b"MZ" + b"\0" * admin.apps.windows_client.SMALLEST)
                install.sign_in()
                self.assertFalse(admin.apps.windows_client.offered(admin.core.APK + "/out"), case)
                self.assertIn(windows_line, html.unescape(self.message(install, "friend1")), case)
                # The setup's own players step, the same message.
                csrf = page_token(install)
                install.client.post("/opendmtq/admin/setup/player", data={"csrf": csrf, "name": "friend2"})
                page = html.unescape(install.client.get("/opendmtq/admin/setup?step=players").get_data(as_text=True))
                self.assertIn("ID: friend2", page, case)
                self.assertIn(windows_line, page, case)

    def test_the_message_says_https_where_the_site_is_on_it(self):
        with Install() as install, mock.patch.multiple(admin.core, PUBLIC_HOST="play.example.com:8790", server_health=lambda fresh=False: {"ok": True, "https": True}):
            install.sign_in()
            self.assertIn("(.apk): https://play.example.com:8790/opendmtq/download.php", self.message(install, "friend1"))
        # Not on a local address, where the server itself keeps visitors on plain HTTP.
        with Install() as install, mock.patch.multiple(admin.core, server_health=lambda fresh=False: {"ok": True, "https": True}):
            install.sign_in()
            self.assertIn(f"(.apk): http://{HOST}/", self.message(install, "friend1"))

    def test_with_the_server_down_the_page_offers_no_dead_link(self):
        with Install() as install:
            install.sign_in()
            page = install.client.get("/opendmtq/admin/", base_url="http://localhost:8791").get_data(as_text=True)
            self.assertNotIn('href="http://localhost/opendmtq/download.php"', page)
            self.assertNotIn("Players can get in", page)

    def test_the_owners_own_button_stays_on_the_address_in_use(self):
        with Install() as install, mock.patch.object(admin.core, "server_health", lambda fresh=False: {"ok": True}):
            # An app players can get: only then does the status page lead to its download page.
            install.app_for(HOST)
            install.sign_in()
            page = install.client.get("/opendmtq/admin/", base_url="http://localhost:8791").get_data(as_text=True)
            self.assertIn('href="http://localhost/opendmtq/download.php"', page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DeviceWordsTest(unittest.TestCase):
    def test_our_own_words_follow_the_language_product_names_do_not(self):
        with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=ko"}):
            self.assertEqual(str(admin.logs.device_words("Script or bot")), "스크립트 또는 봇")
            self.assertEqual(str(admin.logs.device_words("Admin pages")), "관리자 페이지")
            self.assertEqual(str(admin.logs.device_words("Chrome (Android)")), "Chrome (Android)")
        with admin.app.test_request_context():
            self.assertEqual(str(admin.logs.device_words("Game app")), "Game app")


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AutoBackupTest(unittest.TestCase):
    NOW = 1_800_000_000

    def test_due_once_a_day_and_only_after_a_change(self):
        day = 86400
        for newest, changed, due in ((None, 0, True), (self.NOW - 100, self.NOW - 50, False), (self.NOW - day, self.NOW - 50, True),
                                     (self.NOW - day, self.NOW - 2 * day, False)):
            self.assertEqual(admin.backups.auto_backup_due(self.NOW, newest, changed), due, (newest, changed))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PlayersFileTest(unittest.TestCase):
    def rows(self, name):
        return [{"id": 1, "nickname": name, "charts": 2, "total": 300}], {1: {"last": None, "recent": 0}}

    def test_a_name_is_never_read_as_a_formula(self):
        with admin.app.test_request_context():
            for name in ("=1+1", "+cmd", "-2", "@x"):
                body = admin.players.players_csv(*self.rows(name)).get_data(as_text=True)
                self.assertIn(f"1,\"'{name}\",2,300", body)

    def test_a_quote_in_a_name_stays_in_its_field(self):
        with admin.app.test_request_context():
            body = admin.players.players_csv(*self.rows('a"b')).get_data(as_text=True)
            self.assertIn('1,"a""b",2,300', body)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SafetyTest(unittest.TestCase):
    """What the daily backup and the forms must not do to what is there."""

    def database(self, install, good=True):
        path = install.path("state/dmtq.db3")
        con = sqlite3.connect(path)
        con.executescript("""INSERT INTO Member (id, nickname, guid, udid) VALUES (7, 'Doyun', '7', 'a');
                             INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement)
                                 VALUES (1, 7, 100, 'S', 'N', 'N', 900);""")
        con.close()
        if not good:
            # Pages past the first turned to noise: the file still opens and copies, and is not a database any more.
            with open(path, "r+b") as f:
                f.seek(4096)
                f.write(b"\xff" * 4096)
        return path

    def test_a_damaged_database_does_not_become_a_backup(self):
        with Install() as install:
            self.database(install, good=False)
            with self.assertRaises(sqlite3.DatabaseError):
                admin.backups.make_backup("auto")
            self.assertEqual(os.listdir(install.path("backups")), [])

    def test_a_good_one_does_and_leaves_no_partial_file(self):
        with Install() as install:
            self.database(install)
            name = admin.backups.make_backup("admin")
            self.assertEqual(os.listdir(install.path("backups")), [name])

    def test_a_backup_cut_off_half_way_is_not_on_the_list(self):
        with Install() as install:
            self.database(install)
            with open(os.path.join(install.path("backups"), "opendmtq-20260101-000000-auto.tar.gz.part"), "wb") as f:
                f.write(b"half")
            self.assertEqual(admin.backups.backup_files(), [])

    def test_a_page_does_not_leave_an_empty_database_behind(self):
        with Install(database=False) as install:
            install.sign_in()
            install.client.get("/opendmtq/admin/players")
            self.assertFalse(os.path.exists(install.path("state/dmtq.db3")))

    def test_the_daily_backup_does_not_wait_for_a_visitor(self):
        # The worker's thread, started with the service (WORKER=inside, the default; the tests turn its work themselves,
        # OPENDMTQ_WEBHOOK_LOOP=off), looks for it: no page is asked.
        ran = threading.Event()
        with mock.patch.dict(os.environ, {"OPENDMTQ_WEBHOOK_LOOP": "on"}), mock.patch.object(admin.worker, "_inside", []), \
                mock.patch.object(admin.worker, "run", lambda stop: ran.set()):
            thread, _ = admin.worker.start_inside()
            thread.join(5)
        self.assertEqual(thread.name, "worker")
        self.assertTrue(ran.is_set())
        # And its round, when the look is due, looks with nobody on a page.
        with Install():
            looked, stop = [], threading.Event()

            def daily_look():
                looked.append(1)
                stop.set()

            with mock.patch.object(admin.backups, "daily_look", daily_look), mock.patch.object(admin.worker, "BACKUP_EVERY", 0), \
                    mock.patch.object(admin.worker, "figures", lambda: None), mock.patch.object(admin.webhooks, "run_once", lambda: 0):
                admin.worker.run(stop)
            self.assertEqual(looked, [1])

    def test_a_reset_makes_a_backup_first(self):
        with Install() as install:
            self.database(install)
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                seen = admin.players.player_seen(con, 7)
            install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "reset", "seen": seen})
            self.assertTrue(any("-before-player-reset" in name for name in os.listdir(install.path("backups"))))
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM Play").fetchone()[0], 0)

    def test_a_reset_or_a_deletion_takes_the_players_achievements(self):
        # Stored achievements stay whatever the records say, so the records going must take them too: the player's
        # own rows, and nobody else's.
        for action in ("reset", "delete"):
            with Install() as install:
                self.database(install)
                with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                    con.executemany("INSERT INTO AchievementDate (user_id, achievement_id, earned_at) VALUES (?, ?, ?)", [(7, 1, 1800000000), (7, 13, 1800000100), (8, 1, 1800000200)])
                    seen = admin.players.player_seen(con, 7)
                install.sign_in()
                csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
                install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": action, "seen": seen})
                with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                    self.assertEqual(con.execute("SELECT user_id, achievement_id FROM AchievementDate").fetchall(), [(8, 1)], action)

    def test_a_deletion_takes_the_players_game_sign_ins_and_keeps_their_number_taken(self):
        # Player 7 has two phones (a transfer code moved account 9 onto them): the game's sign-ins of both, by the player
        # and by either phone's account, go with them, and nobody else's. Their number stays taken in the game server's
        # count of the highest number handed out (here behind it, as a database restored from a backup can be), so that no
        # new phone gets it and with it a key or a site account of theirs.
        with Install() as install:
            self.database(install)
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                con.execute("UPDATE Member SET puid = '7'")
                con.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (9, 'Doyun', '7', '9', 'b')")
                con.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (8, 'Mina', '8', '8', 'c')")
                con.executemany("INSERT INTO SignIn (access, puid, at, key, guid) VALUES (?, ?, 1, ?, ?)",
                                [("seven", "7", "k7", 7), ("nine-noted", "9", None, None), ("nine", "9", "k9", 7), ("eight", "8", "k8", 8)])
                con.execute("DELETE FROM MemberNumber")
                con.execute("INSERT INTO MemberNumber (last) VALUES (6)")
                seen = admin.players.player_seen(con, 7)
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            install.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "delete", "seen": seen})
            with sqlite3.connect(install.path("state/dmtq.db3")) as con:
                self.assertEqual(con.execute("SELECT guid FROM Member").fetchall(), [("8",)])
                self.assertEqual(con.execute("SELECT access FROM SignIn").fetchall(), [("eight",)])
                self.assertEqual(con.execute("SELECT last FROM MemberNumber").fetchall(), [(7,)])

    def test_no_build_is_deleted_while_it_is_not_clear_which_is_on_offer(self):
        with Install() as install:
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            install.write("apk/out/OpenDMTQ-x.apk", "app")
            install.write("apk/out/latest.json", "{}")
            install.client.post("/opendmtq/admin/app/prune", data={"csrf": csrf})
            self.assertTrue(os.path.exists(install.path("apk/out/OpenDMTQ-x.apk")))

    def test_the_players_file_says_it_is_utf8(self):
        with Install() as install:
            self.database(install)
            install.sign_in()
            self.assertEqual(install.client.get("/opendmtq/admin/players?csv=1").data[:3], b"\xef\xbb\xbf")

    def test_every_pages_title_is_only_a_name(self):
        with Install() as install:
            self.database(install)
            install.sign_in()
            for page in ("players", "maintenance", "songs", "backups", "recordings", "app", "logs", ""):
                html = install.client.get(f"/opendmtq/admin/{page}").get_data(as_text=True)
                title = html.split("<title>", 1)[1].split("</title>", 1)[0]
                self.assertNotIn("<", title, page)
                self.assertLess(len(title), 60, page)

    def test_signing_out_is_said_as_what_went_well(self):
        with Install() as install:
            install.sign_in()
            csrf = re.search(r'name="csrf" value="([^"]*)"', install.client.get("/opendmtq/admin/backups").get_data(as_text=True)).group(1)
            page = install.client.post("/opendmtq/admin/logout", data={"csrf": csrf}, follow_redirects=True).get_data(as_text=True)
            self.assertIn('class="done"', page)
            self.assertNotIn('class="error"', page)

    def test_every_answer_forbids_frames_and_sniffing_and_keeps_its_address_home(self):
        # The values themselves, not the module's table: a change there must change this test too.
        wanted = {"X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}
        with Install() as install:
            client = install.client
            # Before signing in: the sign-in page, the way there from a page, a file of the pages, the API refusing.
            answers = {"sign-in page": client.get("/opendmtq/admin/login"), "redirect": client.get("/opendmtq/admin/"),
                       "static file": client.get("/opendmtq/admin/static/admin.js"),
                       "API": client.get("/opendmtq/api/v1/status")}
            install.sign_in()
            # Signed in: a page, and an address with nothing at it.
            answers["page"] = client.get("/opendmtq/admin/backups")
            answers["not found"] = client.get("/opendmtq/admin/nothing-here")
            for what, r in answers.items():
                # Closed once looked at: a file's answer holds the file open until then.
                with r:
                    for name, value in wanted.items():
                        # Once each: a second, different value would leave a browser to choose.
                        self.assertEqual(r.headers.getlist(name), [value], f"{what}: {name}")

    def test_the_pages_script_and_stylesheets_keep_their_types_whatever_the_system_says(self):
        # On Windows Python takes the types from the registry, where some programs make .js text/plain; under nosniff a
        # browser would not run admin.js. The same list here, as such a registry leaves it, then the service's own types.
        before = {ending: mimetypes.types_map.get(ending) for ending in (".js", ".css")}
        try:
            for ending in before:
                mimetypes.add_type("text/plain", ending)
            with Install() as install:
                # The mistake shows first: without the service's own types the script goes out as plain text.
                with install.client.get("/opendmtq/admin/static/admin.js") as r:
                    self.assertEqual(r.mimetype, "text/plain")
                # What the service does as it starts.
                admin.core.static_types()
                for name, kind in (("admin.js", "text/javascript"), ("admin.css", "text/css"), ("fallback.css", "text/css")):
                    with install.client.get(f"/opendmtq/admin/static/{name}") as r:
                        self.assertEqual(r.mimetype, kind, name)
        finally:
            # The list as it was, for the tests after this one.
            for ending, kind in before.items():
                mimetypes.add_type(kind, ending)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DiskPartsTest(unittest.TestCase):
    """What takes the data disk: everything OpenDMTQ keeps, by its parts, as the folders hold it."""

    def test_every_folder_of_ours_counts_and_a_linked_file_once(self):
        with Install() as inst, mock.patch.object(admin.songs, "CONTENT", inst.path("content")), \
                mock.patch.object(admin.status, "HTTPS", inst.path("https")):
            sizes = {}

            def put(rel, n):
                # n bytes at rel, noted under its part.
                os.makedirs(os.path.dirname(inst.path(rel)), exist_ok=True)
                with open(inst.path(rel), "wb") as f:
                    f.write(b"x" * n)
            parts = {"game": [("content/web/patch/data.lz4", 7000), ("content/songs.json", 300), ("apk/base/client.apk", 5000)],
                     # The recordings alone: the owner's limits beside them are no recording (the Broadcasts page
                     # said 0 B where the status page said 26 B), and go with the rest.
                     "recordings": [("state/live-rec/7/1798000000/0.ts", 4000)],
                     "builds": [("apk/out/OpenDMTQ-a.apk", 3000), ("apk/out/OpenDMTQ-Setup.exe", 2000), ("apk/out/latest.json", 90),
                                ("apk/arm32/libarm32.so", 1500), ("apk/keystore/opendmtq.jks", 40), ("apk/OpenDMTQ-Setup.exe", 2000)],
                     "backups": [("backups/opendmtq-2026-11-12.tar.gz", 900)],
                     "db": [("state/dmtq.db3", 800), ("state/dmtq.db3-wal", 80)],
                     "songs": [("custom/songs/1001/song.fpk", 600)],
                     "rest": [("state/logs/access.log", 200), ("state/admin-settings.json", 20), ("custom/thumbs/a.jpg", 70),
                              ("custom/songList.json", 50), ("https/ca.crt", 10), ("state/live-rec/limits.json", 30)]}
            for part, files in parts.items():
                for rel, n in files:
                    put(rel, n)
                sizes[part] = sum(n for _, n in files)
            # A broadcast's piece in its stream and in its recording, one file with two names: counted with the recording.
            os.makedirs(inst.path("state/live/7"))
            os.link(inst.path("state/live-rec/7/1798000000/0.ts"), inst.path("state/live/7/0.ts"))
            admin.status._disk_cache.clear()
            counted = admin.status.disk_counts()
            self.assertEqual({part: counted[part] for part in parts}, sizes)
            # Every byte written, once.
            self.assertEqual(sum(counted[part] for part in parts), sum(sizes.values()))
            # Through the API's figures too, with the same names the page draws.
            use = admin.status.disk_use(shutil.disk_usage(inst.root))
            self.assertEqual((use["game"], use["builds"], use["rest"]), (sizes["game"], sizes["builds"], sizes["rest"]))
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/").get_data(as_text=True)
            for words in ("Game files", "Apps and runtime", "Logs and the rest"):
                self.assertIn(words, page)

    def test_a_folder_on_another_disk_is_no_part_of_this_one(self):
        # A Kubernetes volume mounted inside the state folder (the recordings') is another disk: not this one's. (No
        # database in the folder: only the recording's bytes count.)
        with Install(database=False) as inst:
            os.makedirs(inst.path("state/live-rec/7/1"))
            with open(inst.path("state/live-rec/7/1/0.ts"), "wb") as f:
                f.write(b"x" * 1000)
            here = os.stat(inst.path("state")).st_dev
            self.assertEqual(admin.insights.folder_size(inst.path("state"), device=here), 1000)
            self.assertEqual(admin.insights.folder_size(inst.path("state"), device=here + 1), 0)
            real = os.lstat
            other = lambda p, *a, **k: os.stat_result((*real(p)[:2], here + 1, *real(p)[3:])) if p.endswith("live-rec") else real(p, *a, **k)
            with mock.patch.object(admin.insights.os, "lstat", other):
                self.assertEqual(admin.insights.folder_size(inst.path("state"), device=here), 0)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class MaintenanceMessageTest(unittest.TestCase):
    """The maintenance notice's message: one limit for the page and the API, and the last one kept with the server."""

    def send(self, inst, message):
        inst.sign_in()
        page = inst.client.get("/opendmtq/admin/maintenance").get_data(as_text=True)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        return inst.client.post("/opendmtq/admin/maintenance", data={"csrf": csrf, "action": "on", "message": message})

    def test_a_long_message_is_refused_in_the_apis_words_and_kept_in_the_field(self):
        with Install() as inst:
            r = self.send(inst, "y" * 201)
            page = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 400)
            self.assertIn("The message is longer than 200 characters.", page)
            # What was typed, to shorten; and the notice still off.
            self.assertIn("y" * 201 + "</textarea>", page)
            self.assertEqual(admin.songs.maintenance(), (False, ""))
            self.assertIn('maxlength="200"', page)

    def test_the_message_stays_on_the_server_not_in_the_cookie(self):
        with Install() as inst:
            self.assertEqual(self.send(inst, "Back at nine.\r\nSorry!").status_code, 302)
            self.assertEqual(admin.songs.maintenance(), (True, "Back at nine.\nSorry!"))
            with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
                self.assertNotIn("maintenance_message", sess)
            # Off again: the field holds it for the next time.
            admin.song_pages.set_notice(False, "")
            self.assertIn("Back at nine.\nSorry!</textarea>", inst.client.get("/opendmtq/admin/maintenance").get_data(as_text=True))

    def test_every_change_of_the_notice_has_a_number_of_its_own(self):
        # GAME-75: on, a new message, the same message again, off, on again: a new number with each change and none with a
        # notice written again unchanged (the admin service's start), and the notice page's address carries it.
        with Install() as inst:
            seen = []
            for on, message, kind in ((True, "Back at nine.", "on"), (True, "Back at ten.", "changed"), (True, "Back at ten.", "changed"),
                                      (False, "", "off"), (True, "", "on")):
                admin.song_pages.set_notice(on, message)
                stamp = admin.songs.maintenance_stamp()
                self.assertEqual(stamp["kind"], kind)
                seen.append(stamp["id"])
            # The same message again changed nothing; every other change went up.
            self.assertEqual(seen[2], seen[1])
            self.assertEqual(seen[:2] + seen[3:], sorted(set(seen)))
            with open(inst.path("custom/web/inspection/status.json"), encoding="utf-8") as f:
                self.assertTrue(json.load(f)["value"]["noti_url"].endswith(f"/inspection/noti.html?v={seen[-1]}"))

    def test_every_change_names_the_change_that_turned_the_maintenance_on(self):
        # GAME-160: /live/state tells a maintenance's end only to the players it told the maintenance to, by the number
        # of the change that turned it on ("since"): the change itself when it turns it on, the same through its new
        # messages and its end, a new one when it is turned on again. An end with nothing on before it (the page's Turn
        # off on a server that never had the notice on) began nothing: its own number, which no player has seen.
        with Install():
            admin.song_pages.set_notice(False, "")
            nothing_on = admin.songs.maintenance_stamp()
            self.assertEqual((nothing_on["kind"], nothing_on["since"]), ("off", nothing_on["id"]))
            sinces = []
            for on, message in ((True, "Back at nine."), (True, "Back at ten."), (False, ""), (True, "")):
                admin.song_pages.set_notice(on, message)
                sinces.append((admin.songs.maintenance_stamp()["id"], admin.songs.maintenance_stamp()["since"]))
            first_on = sinces[0][0]
            self.assertEqual([since for _, since in sinces[:3]], [first_on] * 3)
            # Turned on again: a maintenance of its own, from its own number.
            self.assertEqual(sinces[3][1], sinces[3][0])
            self.assertGreater(sinces[3][0], sinces[2][0])

    def test_a_stamp_from_an_older_server_still_gives_the_end_its_start(self):
        # GAME-160: a maintenance turned on by 0.11.2 or older (a stamp without "since") and ended after the update: its end
        # names the change that turned it on, which the stamp before it was; after a new message of the older server's,
        # nothing to go by, and /live/state tells the end as before.
        with Install() as inst:
            admin.song_pages.set_notice(True, "Back at nine.")
            on = admin.songs.maintenance_stamp()
            del on["since"]
            # As the older server left it (its file, which the migrations copied into ServerState maintenance).
            admin_db.put_state(inst.db, "maintenance", json.dumps(on))
            admin.song_pages.set_notice(False, "")
            self.assertEqual(admin.songs.maintenance_stamp()["since"], on["id"])
            admin.song_pages.set_notice(True, "Back at ten.")
            changed = admin.songs.maintenance_stamp()
            changed["kind"] = "changed"
            del changed["since"]
            admin_db.put_state(inst.db, "maintenance", json.dumps(changed))
            admin.song_pages.set_notice(False, "")
            self.assertNotIn("since", admin.songs.maintenance_stamp())


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PlayerMessageTest(unittest.TestCase):
    def act(self, inst, **form):
        inst.sign_in()
        inst.client.get("/opendmtq/admin/backups")
        with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
            form["csrf"] = sess["csrf"]
        # Sent where the page sends it: the player's address, which says whom the page was loaded for.
        page = inst.client.get("/opendmtq/admin/players").get_data(as_text=True)
        inst.client.post(re.search(r'data-act="(/opendmtq/admin/players/7\?seen=[0-9a-f]+)"', page).group(1), data=form)
        return inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)

    def member(self, name):
        con = sqlite3.connect(admin.core.DB)
        con.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (7, ?, '7', 'u')", (name,))
        con.commit()
        con.close()

    def test_messages_use_the_name(self):
        with Install() as inst:
            self.member("Sena")
            self.assertIn("Sena renamed to Yuna.", self.act(inst, action="rename", name="Yuna"))
        with Install() as inst:
            self.member("Sena")
            self.assertIn("Scores of Sena reset.", self.act(inst, action="reset"))
        with Install() as inst:
            self.member("Sena")
            self.assertIn("Sena deleted.", self.act(inst, action="delete"))

    def test_no_name_yet_says_the_number(self):
        with Install() as inst:
            self.member(" ")
            self.assertIn("Scores of Player 7 reset.", self.act(inst, action="reset"))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class VideoPlayerCopyTest(unittest.TestCase):
    def test_the_recordings_page_uses_no_other_site(self):
        with Install() as inst:
            inst.sign_in()
            source = open(os.path.join(os.path.dirname(admin.__file__), "templates", "recordings.html"), encoding="utf-8").read()
            self.assertNotIn("https://", source)
            self.assertIn("/opendmtq/hls/hls-", source)

    def test_on_its_own_port_it_comes_from_the_server_and_stays(self):
        # No sign-in: the session cookie only goes to the admin pages' address, so the page's browser sends none here.
        with Install() as inst:
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"var Hls;")):
                r = inst.client.get("/opendmtq/hls/hls-1.5.17.min.js")
            self.assertEqual((r.status_code, r.get_data()), (200, b"var Hls;"))
            # What goes with it, by its own name.
            with mock.patch("urllib.request.urlopen", mock.mock_open(read_data=b"(order)")) as asked:
                r = inst.client.get("/opendmtq/hls/order-1.js")
            self.assertEqual((r.status_code, r.get_data()), (200, b"(order)"))
            self.assertTrue(asked.call_args.args[0].full_url.endswith("/opendmtq/hls/order-1.js"))
            admin.assets._css.clear()
            # The server is down now: the copy on the data disk serves.
            with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
                self.assertEqual(inst.client.get("/opendmtq/hls/hls-1.5.17.min.js").get_data(), b"var Hls;")
                self.assertEqual(inst.client.get("/opendmtq/hls/other.js").status_code, 404)
            # Nothing but the player's own name: a backslash is a separator on Windows, where the copy is a file too.
            with mock.patch("urllib.request.urlopen") as asked:
                for name in ("hls-..%5C..%5Cx.min.js", "hls-1.5.17.min.js%5Cx.min.js", "hls-a.min.js", "hls-.min.jsx", "order-.js", "order-1.js%5Cx.js", "order-1.jsx"):
                    self.assertEqual(inst.client.get("/opendmtq/hls/" + name).status_code, 404, name)
            asked.assert_not_called()


def note(inst, what, target="", **kw):
    """A change noted in the record of changes as the pages note one (insights.audit_note through the data layer)."""
    with admin.core.db() as con:
        admin.insights.audit_note(con, what, target, **kw)


def member_rows(path, rows):
    """Members in a game database that has its tables: (id, nickname, udid)."""
    con = sqlite3.connect(path)
    con.executemany("INSERT INTO Member (id, nickname, guid, udid) VALUES (?, ?, CAST(? AS TEXT), ?)",
                    [(i, name, i, udid) for i, name, udid in rows])
    con.commit()
    con.close()


def page_token(inst):
    """The sign-in, and the form token as a browser gets it."""
    inst.sign_in()
    inst.client.get("/opendmtq/admin/backups")
    with inst.client.session_transaction(path="/opendmtq/admin/") as sess:
        return sess["csrf"]


def backup_of(inst, name, make):
    """An archive in the backups folder holding the database make(path) writes."""
    snap = inst.path("snap.db3")
    make(snap)
    with tarfile.open(inst.path(f"backups/{name}"), "w:gz") as tar:
        tar.add(snap, arcname="dmtq.db3")
    os.remove(snap)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class RecordingLimitsAskFirstTest(unittest.TestCase):
    def _rec(self, rid):
        rec = admin.recordings.rec_folder(7, rid)
        os.makedirs(rec)
        with open(os.path.join(rec, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"started": rid, "ended": rid + 4, "duration_ms": 4000, "size": 5 * 1024 ** 3, "songs": []}, f)

    def test_limits_that_would_delete_ask_first(self):
        # A typo in a field deleted recordings at once, with no question, though every other delete asks.
        now = int(time.time())
        with Install() as inst:
            self._rec(now - 86400 * 10)
            self._rec(now - 3600)
            csrf = page_token(inst)
            page = inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "limits", "cap_gb": "20", "days": "1"}).get_data(as_text=True)
            self.assertEqual(admin.recordings.rec_limits()["days"], 30, "saved without the yes")
            self.assertEqual(len(admin.recordings.rec_all()), 2)
            self.assertIn('name="confirmed"', page)
            self.assertRegex(page, r"1 \(5(\.0+)? GB\)")
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "limits", "cap_gb": "20", "days": "1", "confirmed": "1"})
            self.assertEqual(admin.recordings.rec_limits()["days"], 1)

    def test_limits_that_delete_nothing_just_save(self):
        now = int(time.time())
        with Install() as inst:
            self._rec(now - 3600)
            csrf = page_token(inst)
            inst.client.post("/opendmtq/admin/recordings", data={"csrf": csrf, "action": "limits", "cap_gb": "50", "days": "90"})
            self.assertEqual(admin.recordings.rec_limits(), {"cap_gb": 50, "days": 90})

    def test_over_the_total_goes_oldest_first(self):
        now = int(time.time())
        with Install():
            self._rec(now - 7200)
            self._rec(now - 3600)
            self.assertEqual([r["id"] for r in admin.recordings.rec_over_limits(6, 30)], [now - 7200])

    def test_enter_in_a_check_box_presses_no_delete_button(self):
        # The form's first button is what Enter presses: it was a player's "delete all".
        with Install() as inst:
            self._rec(int(time.time()) - 3600)
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/recordings").get_data(as_text=True)
            # The list's own form: the first plain one after the limits' (the broadcasts' settings come before both).
            form = page[page.index('<form method="post" data-inplace>', page.index('class="rec-limits"')):]
            self.assertIn("disabled", form[:form.index("</button>")])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PlayerNumbersComeBackTest(unittest.TestCase):
    def setup(self, inst):
        old_game_database(admin.core.DB, [])
        member_rows(admin.core.DB, [(7, "Sena", "phone-a")])

    def seen(self, inst):
        # Whom the page was loaded for, as its buttons send it: in player 7's address.
        page = inst.client.get("/opendmtq/admin/players").get_data(as_text=True)
        return re.search(r'/opendmtq/admin/players/7\?seen=([0-9a-f]+)"', page).group(1)

    def test_a_stale_page_does_not_touch_the_next_owner_of_a_number(self):
        with Install() as inst:
            self.setup(inst)
            csrf = page_token(inst)
            old = self.seen(inst)
            # Deleted, and a new phone gets the same number while the page stays open.
            con = sqlite3.connect(admin.core.DB)
            con.execute("DELETE FROM Member")
            con.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) "
                        "VALUES (1, 7, 900, 'A', 'N', 'N', 900)")
            con.commit()
            con.close()
            member_rows(admin.core.DB, [(7, "New", "phone-b")])
            r = inst.client.post("/opendmtq/admin/players/7", data={"csrf": csrf, "action": "reset", "seen": old})
            self.assertEqual(r.status_code, 302)
            con = sqlite3.connect(admin.core.DB)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM Play").fetchone()[0], 1, "the new player's score went")
            con.close()

    def test_a_number_nobody_has_says_so(self):
        with Install() as inst:
            self.setup(inst)
            csrf = page_token(inst)
            inst.client.post("/opendmtq/admin/players/5555", data={"csrf": csrf, "action": "live-on", "seen": "x"})
            page = inst.client.get("/opendmtq/admin/players").get_data(as_text=True)
            self.assertIn("There is no player 5555.", page)
            con = sqlite3.connect(admin.core.DB)
            has = con.execute("SELECT name FROM sqlite_master WHERE name = 'LiveSwitch'").fetchone()
            self.assertFalse(has and con.execute("SELECT COUNT(*) FROM LiveSwitch WHERE guid = 5555").fetchone()[0])
            con.close()

    def test_a_player_without_a_name_row_does_not_break_the_page(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            member_rows(admin.core.DB, [(7, None, "phone-a")])
            inst.sign_in()
            self.assertEqual(inst.client.get("/opendmtq/admin/players").status_code, 200)

    def test_a_name_with_a_byte_that_is_no_utf8_does_not_break_the_pages(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            # A name ending in byte C0, stored as text, as an older server's database can hold it.
            con = sqlite3.connect(admin.core.DB)
            con.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (7, CAST(? AS TEXT), '7', 'phone-a')", (b"Made\xc0",))
            con.commit()
            con.close()
            # Read with U+FFFD for the byte, the rest as it is.
            with admin.core.db() as con:
                self.assertEqual([r["nickname"] for r in con.execute(admin.core.PLAYER_ROWS, (admin.core.CHECK_UDID,))], ["Made�"])
            inst.sign_in()
            for page in ("/opendmtq/admin/players", "/opendmtq/admin/"):
                with self.subTest(page):
                    r = inst.client.get(page)
                    self.assertEqual(r.status_code, 200)
            self.assertIn("Made�", inst.client.get("/opendmtq/admin/players").get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PlayersPageFormsTest(unittest.TestCase):
    """The Players page with many players: one form for every row's switch, and More's panel once, made for a row when it
    opens (admin.js). A form for the switch and More's three in every row made the page slow to lay out and to style."""

    def page(self, inst, players, lang="en"):
        """The page, signed in, with that many players (Player1, Player2...), in that language."""
        old_game_database(admin.core.DB, [])
        member_rows(admin.core.DB, [(i, f"Player{i}", f"phone-{i}") for i in range(1, players + 1)])
        inst.client.set_cookie("opendmtq_lang", lang)
        inst.sign_in()
        return inst.client.get("/opendmtq/admin/players").get_data(as_text=True)

    def test_the_rows_share_one_form_whatever_their_number(self):
        counts = []
        for players in (1, 40):
            with Install() as inst:
                page = self.page(inst, players)
                # None in the list itself.
                self.assertNotIn("<form", page[page.index("<tbody>"):page.index("</tbody>")])
                counts.append(page.count("<form"))
        # The switches' one, More's in its template, the Game card's two, the sign-out and the question's: as many for 1
        # player as for 40.
        self.assertEqual(counts, [6, 6])

    def test_a_switch_sends_the_one_form_to_its_players_address(self):
        with Install() as inst:
            page = self.page(inst, 3)
            with sqlite3.connect(admin.core.DB) as con:
                seen = admin.players.player_seen(con, 2)
            # Player 2's switch: a button of the one form, sent to their address, which says whom the page saw there.
            address = f"/opendmtq/admin/players/2?seen={seen}"
            self.assertIn(f'form="player-switch" formaction="{address}" name="action" value="live-on"', page)
            # The one form holds the token; a press sends it with the button's action, as a browser does with no script.
            csrf = re.search(r'<form id="player-switch" method="post" hidden data-inplace><input type="hidden" name="csrf" value="([^"]+)">', page).group(1)
            self.assertEqual(inst.client.post(address, data={"csrf": csrf, "action": "live-on"}).status_code, 302)
            with sqlite3.connect(admin.core.DB) as con:
                self.assertEqual(con.execute("SELECT guid, live FROM LiveSwitch").fetchall(), [(2, 1)])
                # The number goes to a new phone while the page stays open: the same press changes nothing for them.
                con.execute("DELETE FROM Member WHERE id = 2")
            member_rows(admin.core.DB, [(2, "Next", "phone-new")])
            inst.client.post(address, data={"csrf": csrf, "action": "live-off"})
            self.assertIn("That page was out of date", inst.client.get("/opendmtq/admin/players").get_data(as_text=True))
            with sqlite3.connect(admin.core.DB) as con:
                self.assertEqual(con.execute("SELECT guid, live FROM LiveSwitch").fetchall(), [(2, 1)])

    def test_more_is_one_panel_with_places_for_the_player_in_the_pages_language(self):
        for lang, ask, nameless in (("en", "Reset the scores and play history of {who}?", "Player {id}"),
                                    ("ko", "{who}의 점수와 플레이 기록을 모두 초기화할까요?", "플레이어 {id}")):
            with Install() as inst:
                page = self.page(inst, 2, lang)
                more = re.search(r'<template id="player-more">(.*?)</template>', page, re.S).group(1)
                # Its words keep a place for the player's name and number, filled in for a row when it opens.
                self.assertIn(f'data-ask="{ask}', more)
                self.assertIn(f'placeholder="{nameless}"', more)
                # A row says what that takes: the player's address, the name to change, the name to say, the number.
                with sqlite3.connect(admin.core.DB) as con:
                    seen = admin.players.player_seen(con, 2)
                self.assertIn(f'<details class="row-more" data-act="/opendmtq/admin/players/2?seen={seen}" data-name="Player2" '
                              f'data-who="Player2" data-id="2">', page)
                # Enter in the name presses Rename, the form's first button, and nothing else: the switches' form has no
                # field to type in.
                self.assertEqual(re.findall(r'<button[^>]*value="(\w+)"', more), ["rename", "reset", "delete"])
                switches = re.search(r'<form id="player-switch"[^>]*>(.*?)</form>', page).group(1)
                self.assertNotRegex(switches, r'<input(?![^>]*type="hidden")')


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class RestoreRefusesAndRescuesTest(unittest.TestCase):
    NAME = "opendmtq-20200101-000000-manual.tar.gz"

    def post(self, inst, csrf):
        return inst.client.post(f"/opendmtq/admin/backups/{self.NAME}", data={"csrf": csrf, "action": "restore"})

    def test_a_damaged_live_database_can_be_restored(self):
        # The safety copy cannot be made of a file that is no database: refusing left no way out.
        with Install() as inst:
            backup_of(inst, self.NAME, lambda p: (old_game_database(p, []), member_rows(p, [(7, "Sena", "a")])))
            csrf = page_token(inst)
            with open(admin.core.DB, "wb") as f:
                f.write(b"this is no database" * 100)
            self.post(inst, csrf)
            con = sqlite3.connect(admin.core.DB)
            self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
            con.close()
            kept = [n for n in os.listdir(os.path.dirname(admin.core.DB)) if ".damaged-" in n]
            self.assertEqual(len(kept), 1)
            with open(os.path.join(os.path.dirname(admin.core.DB), kept[0]), "rb") as f:
                self.assertTrue(f.read().startswith(b"this is no database"))
            self.assertIn(kept[0], inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))

    def test_every_way_the_live_file_goes_bad_has_its_way_back(self):
        # ADM-662: from the Backups page, with the pages on a file that is cut short, overwritten, emptied, or no file at all.
        from .spoil import KINDS, spoil
        for kind, state in KINDS.items():
            with self.subTest(kind), Install() as inst:
                backup_of(inst, self.NAME, lambda p: (old_game_database(p, []), member_rows(p, [(7, "Sena", "a")])))
                csrf = page_token(inst)
                spoil(admin.core.DB, kind)
                # What the pages say meanwhile is no 500 but that the database cannot be read.
                self.assertNotEqual(inst.client.get("/opendmtq/admin/backups").status_code, 500)
                self.post(inst, csrf)
                con = sqlite3.connect(admin.core.DB)
                self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
                con.close()
                kept = [n for n in os.listdir(os.path.dirname(admin.core.DB)) if ".damaged-" in n and not n.endswith(("-wal", "-shm"))]
                self.assertEqual(len(kept), 1 if state == "damaged" else 0)

    def test_one_the_server_may_not_read_is_not_replaced(self):
        # ADM-662: it holds everything still.
        with Install() as inst:
            backup_of(inst, self.NAME, lambda p: (old_game_database(p, []), member_rows(p, [(7, "Sena", "a")])))
            csrf = page_token(inst)
            with open(admin.core.DB, "rb") as f:
                before = f.read()
            with mock.patch.object(admin.backups.sqlite_file, "state", return_value=("denied", "")):
                self.post(inst, csrf)
            self.assertIn("the server may not read and write its database file", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))
            with open(admin.core.DB, "rb") as f:
                self.assertEqual(len(f.read()), len(before))
            self.assertEqual([n for n in os.listdir(os.path.dirname(admin.core.DB)) if ".damaged-" in n], [])

    def test_a_damaged_databases_own_backup_brings_working_providers(self):
        # DB-192: a backup leaves the server's keys out, and a damaged database tells none: the key the providers' secrets
        # are encrypted with, which this run read, goes into the restored database, so that the backup's providers (this
        # server's own) sign in again with nothing typed.
        from opendmtq_tools.signin import providers, secrets
        with Install() as inst:
            with admin.core.db() as db:
                made = providers.add(db, {"kind": "oidc", "name": "Our sign-in", "settings": {"preset": "oidc", "issuer": "https://id.example.com",
                                                  "client_id": "opendmtq"}, "secrets": {"client_secret": "a-made-up-secret"}})
                key = db.value("SELECT secret FROM ServerKey WHERE name = 'secrets'")
            with admin.core.app.test_request_context():
                name = admin.backups.make_backup("manual")
            with open(admin.core.DB, "wb") as f:
                f.write(b"this is no database" * 100)
            csrf = page_token(inst)
            inst.client.post(f"/opendmtq/admin/backups/{name}", data={"csrf": csrf, "action": "restore"})
            with admin.core.db() as db:
                self.assertEqual(db.value("SELECT secret FROM ServerKey WHERE name = 'secrets'"), key)
                self.assertEqual(secrets.state(db, made.id, "client_secret", providers.one(db, made.id).sealed["client_secret"]), "set")
                self.assertEqual(providers.one(db, made.id).secret(db, "client_secret"), "a-made-up-secret")

    def test_an_archive_with_the_wrong_columns_changes_nothing(self):
        # The right table names over the wrong columns replaced the live database, then a bare 500.
        def wrong(path):
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE Member (a, b)")
            con.execute("CREATE TABLE Play (a, b)")
            con.commit()
            con.close()
        with Install() as inst:
            backup_of(inst, self.NAME, wrong)
            old_game_database(admin.core.DB, [])
            member_rows(admin.core.DB, [(7, "Sena", "a")])
            csrf = page_token(inst)
            self.assertEqual(self.post(inst, csrf).status_code, 302)
            r = inst.client.get("/opendmtq/admin/players")
            self.assertEqual(r.status_code, 200)
            self.assertIn("Not restored", r.get_data(as_text=True))
            con = sqlite3.connect(admin.core.DB)
            self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
            con.close()

    def test_a_cut_off_archive_is_said_in_the_pages_language(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            with open(inst.path(f"backups/{self.NAME}"), "wb") as f:
                f.write(b"\x1f\x8b\x08\x00garbage")
            csrf = page_token(inst)
            inst.client.get("/opendmtq/admin/lang?to=ko")
            self.assertEqual(self.post(inst, csrf).status_code, 302)
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn("복원하지 않았습니다: 이 파일은 읽을 수 있는 백업이 아닙니다", page)

    def test_a_backup_of_no_songs_takes_later_flags_away(self):
        # With nothing in custom/ the archive said nothing about it: hidden flags from after it stayed.
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            name = admin.backups.make_backup("manual")
            with tarfile.open(inst.path(f"backups/{name}")) as tar:
                self.assertIn("custom", tar.getnames())
            with open(inst.path("custom/hidden.json"), "w", encoding="utf-8") as f:
                json.dump([5], f)
            csrf = page_token(inst)
            with mock.patch.object(admin.songs, "rebuild"):
                inst.client.post(f"/opendmtq/admin/backups/{name}", data={"csrf": csrf, "action": "restore"})
            self.assertFalse(os.path.exists(inst.path("custom/hidden.json")))

    def _another_pcs_backup(self, inst):
        """A backup whose signing key is not this server's, and this server's own key."""
        os.makedirs(inst.path("apk/keystore"))
        with open(inst.path("apk/keystore/opendmtq.jks"), "wb") as f:
            f.write(b"this server's key")
        snap, theirs = inst.path("snap.db3"), inst.path("theirs.jks")
        old_game_database(snap, [])
        with open(theirs, "wb") as f:
            f.write(b"the other PC's key")
        with tarfile.open(inst.path(f"backups/{self.NAME}"), "w:gz") as tar:
            tar.add(snap, arcname="dmtq.db3")
            tar.add(theirs, arcname="keystore/opendmtq.jks")
        old_game_database(admin.core.DB, [])

    def test_another_pcs_key_is_told_with_what_this_install_has(self):
        # A host install and the Windows bundle were told to run ./opendmtq restore --with-key, a command only Docker
        # Compose's command line has. Every install has the backup's Restore the signing key under its More now, which
        # the words name; Docker Compose's command line's key-only restore beside it (ADM-522).
        host_commands = {"setup", "run", "start", "stop", "restart", "status", "import", "apk", "runtime", "host", "check",
                         "service"}
        for host_install in (True, False):
            with self.subTest(host_install=host_install), Install() as inst, \
                    mock.patch.object(admin.setup, "HOST_INSTALL", host_install):
                self._another_pcs_backup(inst)
                csrf = page_token(inst)
                self.post(inst, csrf)
                page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
                self.assertIn("holds another signing key than this server", page)
                self.assertIn("<b>Restore the signing key</b> puts it in place", page)
                self.assertNotIn("--with-key", page)
                named = set(re.findall(r"\./opendmtq (\w+)", page)) | set(re.findall(r"OpenDMTQ\.exe (\w+)", page))
                if host_install:
                    self.assertEqual(named - host_commands, set(), "a command this install lacks")
                else:
                    self.assertIn(f"./opendmtq restore {self.NAME} --key-only", page)

    def test_the_key_alone_is_offered_where_a_backup_holds_one(self):
        # ADM-535: Restore the signing key under a backup's More only where it holds a key (not another server's data, not
        # a backup made before the first app's build); its question names the backup by its day, not by its file in its
        # bold words, and says the key in use goes aside only where there is one; the API says which hold a key (before:
        # offered on every backup, the "no key" band after the question, which promised to keep a key that was not there).
        def more(page, name):
            row = page[page.rindex("<tr>", 0, page.index(f">{name}<")):]
            return row[:row.index("</tr>")]

        def question(row):
            ask = html.unescape(re.search(r'data-ask="([^"]*)"[^>]*><input type="hidden" name="csrf" value="[^"]*">'
                                          r'<input type="hidden" name="action" value="key">', row).group(1))
            return ask.split("?")[0], ask

        with Install() as inst:
            self._another_pcs_backup(inst)
            backup_of(inst, "opendmtq-server-backup-20200102-000000-before-replace.tar.gz", lambda p: old_game_database(p, []))
            backup_of(inst, "opendmtq-server-backup-20200103-000000-admin.tar.gz", lambda p: old_game_database(p, []))
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn('value="key"', more(page, self.NAME))
            for keyless in ("opendmtq-server-backup-20200102-000000-before-replace.tar.gz",
                            "opendmtq-server-backup-20200103-000000-admin.tar.gz"):
                self.assertNotIn('value="key"', more(page, keyless))
                # ADM-564: Delete alone in the row, no More of one button.
                self.assertIn('value="delete"', more(page, keyless))
                self.assertNotIn('class="row-more"', more(page, keyless))
            self.assertIn('class="row-more"', more(page, self.NAME))

            # ADM-564: every question names its backup by its day, not by its file; the restore of another server's data
            # says what it does to this server's (before: the same words as this server's own, the file's whole name).
            def asked(row, action):
                return html.unescape(re.search(r'data-ask="([^"]*)"[^>]*><input type="hidden" name="csrf" value="[^"]*">'
                                               r'<input type="hidden" name="action" value="' + action + '">', row).group(1))
            other = "opendmtq-server-backup-20200102-000000-before-replace.tar.gz"
            for name in (self.NAME, other):
                for action in ("restore", "delete"):
                    self.assertNotIn(name, asked(more(page, name), action))
            self.assertTrue(asked(more(page, self.NAME), "restore").startswith("Restore the backup of "))
            # By the day it was made (its file's time).
            self.assertRegex(asked(more(page, other), "restore"), r"^Restore another server's data, kept on \d{4}-\d\d-\d\d")
            self.assertIn("This server's players and plays give way to that server's", asked(more(page, other), "restore"))
            self.assertRegex(asked(more(page, other), "delete"), r"^Delete the backup of \d{4}-\d\d-\d\d")
            inst.client.set_cookie("opendmtq_lang", "ko")
            ko = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn("다른 서버의 데이터로 복원할까요? 이 서버의 플레이어와 플레이는 그 서버의 것으로 바뀝니다.",
                          asked(more(ko, other), "restore"))
            inst.client.set_cookie("opendmtq_lang", "en")
            bold, ask = question(more(page, self.NAME))
            self.assertNotIn(self.NAME, bold)
            self.assertIn("The key in use now is kept beside it", ask)
            self.assertEqual({f["name"]: admin.api.backup_view(f)["key"] for f in admin.backups.listing()},
                             {self.NAME: True, "opendmtq-server-backup-20200102-000000-before-replace.tar.gz": False,
                              "opendmtq-server-backup-20200103-000000-admin.tar.gz": False})
            # No key in place (the case the action is for): the question keeps none aside.
            os.remove(inst.path("apk/keystore/opendmtq.jks"))
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            bold, ask = question(more(page, self.NAME))
            self.assertNotIn("kept beside it", ask)
            inst.client.set_cookie("opendmtq_lang", "ko")
            bold, ask = question(more(inst.client.get("/opendmtq/admin/backups").get_data(as_text=True), self.NAME))
            self.assertNotIn(self.NAME, bold)
            self.assertNotIn("따로 보관", ask)

    def test_the_signing_key_alone_comes_back_from_its_more(self):
        # Under a backup's More, Restore the signing key: its key in place of this server's, the key before it kept
        # beside it, the database and the rest as they are, the app built again with it (ADM-522; before, a whole
        # restore was the only way, and it took the database back to the backup's day: on a host install and the
        # Windows bundle not even that, by hand in the key's folder).
        with Install() as inst:
            self._another_pcs_backup(inst)
            member_rows(admin.core.DB, [(7, "Sena", "a")])
            csrf = page_token(inst)
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn('<details class="row-more">', page)
            self.assertIn('value="key"', page)
            self.assertIn(">Restore the signing key</button>", page)
            with mock.patch.object(admin.apps, "start_build", return_value=("job1", HOST)) as build:
                r = inst.client.post(f"/opendmtq/admin/backups/{self.NAME}", data={"csrf": csrf, "action": "key"})
            self.assertEqual(r.status_code, 302)
            build.assert_called_once()
            said = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            # Named by its day, as its question named it (ADM-568).
            self.assertRegex(said, r"The signing key of the backup of \d{4}-\d\d-\d\d \d\d:\d\d is in place\.")
            self.assertIn("The app is being built again with it", said)
            with open(inst.path("apk/keystore/opendmtq.jks"), "rb") as f:
                self.assertEqual(f.read(), b"the other PC's key")
            kept = [n for n in os.listdir(inst.path("apk")) if n.startswith("keystore-before-")]
            self.assertEqual(len(kept), 1)
            self.assertIn(f"<code>{kept[0]}</code>", said)
            with open(inst.path(f"apk/{kept[0]}/opendmtq.jks"), "rb") as f:
                self.assertEqual(f.read(), b"this server's key")
            # The database as it was: Sena is still there, whom the backup does not have.
            con = sqlite3.connect(admin.core.DB)
            try:
                self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
            finally:
                con.close()
            # Once more: the key in place already, said, nothing changed.
            r = inst.client.post(f"/opendmtq/admin/backups/{self.NAME}", data={"csrf": csrf, "action": "key"})
            said = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertRegex(said, r"The signing key in the backup of \d{4}-\d\d-\d\d \d\d:\d\d is the one in use already: nothing "
                                   r"changed")
            self.assertEqual(len([n for n in os.listdir(inst.path("apk")) if n.startswith("keystore-before-")]), 1)
            # The key gone, its password left in the folder: no key in use before, and none is said to be kept (DEP-371).
            os.remove(inst.path("apk/keystore/opendmtq.jks"))
            inst.write("apk/keystore/password.txt", "left")
            with mock.patch.object(admin.apps, "start_build", return_value=("job1", HOST)), \
                    mock.patch.object(admin.backups, "kept_key_folder", lambda: inst.path("apk/keystore-before-2")):
                inst.client.post(f"/opendmtq/admin/backups/{self.NAME}", data={"csrf": csrf, "action": "key"})
            said = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertIn("is in place.", said)
            self.assertNotIn("The key in use before is kept", said)

    def test_a_restore_by_a_host_installs_command_line(self):
        # `opendmtq restore` runs the pages' own restore in a process of its own (opendmtq_tools/restore.py), whether the server runs or
        # not: onto the database there is, a damaged one and none, with the key or the key alone; what came of it is its last line.
        with Install() as inst:
            member_rows(admin.core.DB, [(7, "Sena", "a")])
            os.makedirs(inst.path("apk/keystore"))
            inst.write("apk/keystore/opendmtq.jks", "the backup's key")
            name = admin.backups.make_backup("manual")
            inst.write("apk/keystore/opendmtq.jks", "another key")

            def restore(*words, archive=inst.path(f"backups/{name}")):
                """The command as the host program runs it: (its status, what its last line says)."""
                e = dict(os.environ, OPENDMTQ_DB=inst.db, OPENDMTQ_STATE=inst.path("state"), OPENDMTQ_APK=inst.path("apk"), OPENDMTQ_BACKUPS=inst.path("backups"),
                         OPENDMTQ_CUSTOM=inst.path("custom"), OPENDMTQ_HOST_INSTALL="yes", PUBLIC_HOST=HOST, ADMIN_USER="admin", ADMIN_PASSWORD="pw")
                e.pop("DATABASE_URL", None)
                r = subprocess.run([sys.executable, "-m", "opendmtq_tools.restore", archive, *words], env=e, capture_output=True, text=True, timeout=120)
                return r.returncode, json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else r.stderr

            def rows(sql):
                con = sqlite3.connect(inst.db)
                try:
                    return con.execute(sql).fetchall()
                finally:
                    con.close()
            with sqlite3.connect(inst.db) as con:
                con.execute("UPDATE Member SET nickname = 'Riku'")
            code, came = restore()
            self.assertEqual((code, came["done"], came["missing"], came["kept"], came["key"]), (0, True, False, None, "other"), came)
            self.assertIn("-before-restore", came["saved"])
            self.assertEqual(came["known"]["secrets"], [])
            self.assertEqual(rows("SELECT nickname FROM Member"), [("Sena",)])
            # In the record of changes, by the command.
            self.assertIn(("backup_action:restore", name, "./opendmtq restore"), rows("SELECT what, target, who FROM AuditLog"))
            # The owner signs in to the site as before, with a damaged file too, which is kept, and with none.
            with open(inst.db, "r+b") as f:
                f.write(b"\0" * 4096)
            code, came = restore("--with-key")
            self.assertEqual((code, came["saved"], came["key"]), (0, None, "restored"), came)
            self.assertTrue(os.path.isfile(inst.path("state/" + came["kept"])), came)
            self.assertTrue(os.path.isdir(came["key_kept"]), came)
            with open(inst.path("apk/keystore/opendmtq.jks"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "the backup's key")
            os.remove(inst.db)
            code, came = restore()
            self.assertEqual((code, came["missing"], came["key"], rows("SELECT nickname FROM Member")), (0, True, "same", [("Sena",)]), came)
            # A server with no key takes the backup's, as with Docker Compose.
            os.remove(inst.path("apk/keystore/opendmtq.jks"))
            code, came = restore()
            self.assertEqual((code, came["key"], came["key_kept"]), (0, "restored", None), came)
            self.assertEqual(rows("SELECT COUNT(*) FROM ServerKey WHERE name = 'owner'"), [(1,)])
            # What cannot be put back, in the page's words, and nothing changed.
            self.assertEqual(restore("--key-only")[0], 1)
            self.assertIn("is the one in use already: nothing changed", restore("--key-only")[1]["why"])
            inst.write("backups/broken.tar.gz", "no archive")
            code, came = restore(archive=inst.path("backups/broken.tar.gz"))
            self.assertEqual((code, came["done"], came["why"][:13]), (1, False, "Not restored:"), came)
            self.assertEqual(rows("SELECT nickname FROM Member"), [("Sena",)])
            # One at a time, with the Backups page's of the running server too.
            before = len(os.listdir(inst.path("backups")))
            with admin.backups.restoring():
                code, came = restore()
            self.assertEqual((code, came), (1, {"done": False, "why": "A restore, a repair or a deletion of the server's data is running. "
                                                                         "Try again when it has finished."}))
            self.assertEqual(len(os.listdir(inst.path("backups"))), before)

    def test_a_backup_and_its_restore_work_beside_the_backups_not_in_tmp(self):
        # This service's /tmp is a tmpfs in memory with Docker Compose (1.5 GB): a server whose database and added songs
        # were larger had backups it could make but not restore ("the disk is full", with the disk far from full). The
        # snapshot and the unpacking are beside the backups now: with a /tmp that takes nothing, a backup and its restore
        # both work, and nothing of their work stays there (ADM-220; before, it unpacked in /tmp and could not restore).
        with Install() as inst, mock.patch.object(admin.songs, "rebuild"):
            old_game_database(admin.core.DB, [])
            member_rows(admin.core.DB, [(7, "Sena", "a")])
            os.makedirs(inst.path("custom/songs/9001"))
            with open(inst.path("custom/songs/9001/9001.webm"), "wb") as f:
                f.write(os.urandom(4096))
            with mock.patch.object(tempfile, "tempdir", inst.path("no-tmp")):
                name = admin.backups.make_backup("manual")
                with sqlite3.connect(admin.core.DB) as con:
                    con.execute("UPDATE Member SET nickname = 'Riku'")
                shutil.rmtree(inst.path("custom/songs"))
                said, done = admin.backups.restore_backup(name, inst.path(f"backups/{name}"))
            self.assertTrue(done, said)
            with sqlite3.connect(admin.core.DB) as con:
                self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
            self.assertTrue(os.path.isfile(inst.path("custom/songs/9001/9001.webm")))
            self.assertEqual([n for n in os.listdir(admin.core.BACKUPS) if not n.endswith(".tar.gz")], [])

    @staticmethod
    def changed_copies(inst):
        """A backup stored as it is (as one with more added songs than STORE_ONLY_FROM is), a player's name in its bytes,
        and copies of it changed after it was made: a letter of that name, a byte a third of the way in, its check at the
        end, its second half gone. Returns (its name, the good bytes, {what changed: the bytes})."""
        # The server's own players where it has them (the API's tests), else one.
        with sqlite3.connect(admin.core.DB) as con:
            has_players = con.execute("SELECT 1 FROM Member WHERE id = 7").fetchone()
        if not has_players:
            member_rows(admin.core.DB, [(7, "Sena", "a")])
        with sqlite3.connect(admin.core.DB) as con:
            con.execute("UPDATE Member SET nickname = 'SenaProbeName' WHERE id = 7")
        with mock.patch.object(admin.backups, "STORE_ONLY_FROM", -1):
            name = admin.backups.make_backup("manual")
        with open(inst.path(f"backups/{name}"), "rb") as f:
            good = f.read()
        at, third = good.find(b"SenaProbeName"), len(good) // 3
        assert at > 0, "the name is not in the archive's bytes: it was compressed"
        return name, good, {"a letter of the name": good[:at] + b"SenaProbeNamf" + good[at + 13:],
                            "a byte a third in": good[:third] + bytes([good[third] ^ 0xFF]) + good[third + 1:],
                            "its check": good[:-8] + bytes([good[-8] ^ 0xFF]) + good[-7:],
                            "its second half gone": good[:len(good) // 2]}

    def test_a_backup_whose_bytes_changed_after_it_was_made_is_not_restored(self):
        # Nothing read the archive's gzip check (tar stops at its own end): a backup stored as it is, a letter of a
        # player's name changed in it, was restored "done" with the changed name, its database passing its own check.
        # Each copy is refused in words, in both languages, and the live database stays as it is (ADM-221).
        with Install() as inst:
            name, _, changed = self.changed_copies(inst)
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("UPDATE Member SET nickname = 'Now'")
            for i, (what, data) in enumerate(changed.items()):
                copy = f"opendmtq-server-backup-2026010{i}-000000-uploaded.tar.gz"
                with open(inst.path(f"backups/{copy}"), "wb") as f:
                    f.write(data)
                said, done = admin.backups.restore_backup(copy, inst.path(f"backups/{copy}"))
                self.assertFalse(done, what)
                self.assertEqual(said, [("bad", "Not restored: that archive changed or was cut short after it was made.")], what)
                with sqlite3.connect(admin.core.DB) as con:
                    self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Now",)], what)
            csrf = page_token(inst)
            inst.client.get("/opendmtq/admin/lang?to=ko")
            inst.client.post(f"/opendmtq/admin/backups/{copy}", data={"csrf": csrf, "action": "restore"})
            self.assertIn("복원하지 않았습니다: 압축 파일이 만들어진 뒤에 바뀌었거나 잘렸습니다.",
                          inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))
            # The backup as it was made restores.
            self.assertTrue(admin.backups.restore_backup(name, inst.path(f"backups/{name}"))[1])

    def test_what_a_stopped_backup_or_restore_left_beside_the_backups_goes_at_the_next_start(self):
        # Its folder with what it unpacked, as old as a .part left by a stopped backup: cleared; one at work now stays.
        with Install() as inst:
            old = inst.path("backups/.restoring-old")
            os.makedirs(os.path.join(old, "custom"))
            with open(os.path.join(old, "dmtq.db3"), "wb") as f:
                f.write(b"x")
            os.utime(old, (time.time() - 7200, time.time() - 7200))
            os.makedirs(inst.path("backups/.backing-up-now"))
            admin.backups.clear_partial_backups()
            self.assertEqual(sorted(os.listdir(admin.core.BACKUPS)), [".backing-up-now"])

    def test_two_backups_in_one_second_keep_both(self):
        with Install():
            old_game_database(admin.core.DB, [])
            with mock.patch.object(admin.backups.datetime, "datetime") as clock:
                clock.now.return_value.strftime.return_value = "20260101-000000"
                first, second = admin.backups.make_backup("manual"), admin.backups.make_backup("manual")
            self.assertNotEqual(first, second)
            self.assertEqual(len(os.listdir(admin.core.BACKUPS)), 2)

    def test_one_restore_at_a_time(self):
        with Install() as inst:
            backup_of(inst, self.NAME, lambda p: old_game_database(p, []))
            old_game_database(admin.core.DB, [])
            csrf = page_token(inst)
            with admin.backups._restoring:
                self.post(inst, csrf)
            self.assertIn("A restore, a repair or a deletion of the server's data is running", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))

    def test_a_failed_upload_leaves_no_backup(self):
        with Install() as inst:
            csrf = page_token(inst)
            with mock.patch("werkzeug.datastructures.FileStorage.save", side_effect=OSError(errno.ENOSPC, "full")):
                r = inst.client.post("/opendmtq/admin/backups", data={"csrf": csrf, "action": "upload", "file": (io.BytesIO(b"x" * 10), "a.tar.gz")},
                                     content_type="multipart/form-data")
            self.assertEqual(r.status_code, 302)
            self.assertEqual(os.listdir(admin.core.BACKUPS), [])
            self.assertIn("the disk is full", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SignInWithAnyTextTest(unittest.TestCase):
    def test_a_password_in_korean_is_wrong_not_a_crash(self):
        with Install() as inst:
            r = inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "비밀번호"})
            self.assertEqual(r.status_code, 200)
            self.assertIn("Wrong ID or password", r.get_data(as_text=True))

    def test_a_korean_password_can_be_the_password(self):
        with Install() as inst, mock.patch.object(admin.core, "PASSWORD", "비밀번호"):
            self.assertEqual(inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "비밀번호"}).status_code, 302)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class ServerLookTest(unittest.TestCase):
    """ADM-116: the frame every page's script asks for (look()): the bar's word and the sentence above the page as they stand
    now, so that they come and go with the game server on a page left open. Before: no such thing, and both stayed as the
    page was first drawn."""

    def look(self, inst, health, page="players_page"):
        with mock.patch.object(admin.core, "server_health", lambda fresh=False: health):
            r = inst.client.get(f"/opendmtq/admin/look?for={page}", headers={"X-Requested-With": "fetch"})
        return r.status_code, r.get_data(as_text=True)

    def alert(self, text):
        """What the sentence's place holds, without its spaces."""
        return re.search(r'<div id="server-alert">(.*?)</div>\s*\n', text, re.S).group(1).strip()

    def test_the_word_and_the_sentence_come_and_go_with_the_server(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            inst.sign_in()
            for health, down in ((None, True), ({"ok": True}, False), (None, True), ({"ok": True}, False)):
                status, text = self.look(inst, health)
                self.assertEqual(status, 200)
                self.assertEqual("OFFLINE</span>" in text, down)
                self.assertEqual("The game server is not answering" in self.alert(text), down)
                if not down:
                    self.assertEqual(self.alert(text), "")

    def test_the_page_that_asks_keeps_its_own_rules(self):
        # A server waiting for the game's files: the setup's pages say so in their first step, not above the page.
        waiting = {"ok": False, "database": True, "writable": True, "game_data": False}
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            inst.sign_in()
            self.assertIn("setup", self.alert(self.look(inst, waiting, "players_page")[1]))
            self.assertEqual(self.alert(self.look(inst, waiting, "setup_page")[1]), "")

    def test_signed_out_it_is_a_plain_refusal(self):
        with Install() as inst:
            self.assertEqual(self.look(inst, None)[0], 401)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class VersionByTheWordmarkTest(unittest.TestCase):
    """ADM-581: the bar of every page shows the server's version under ADMIN once signed in, without the commit of a copy
    past its release, and nothing of it before the sign-in; ADMIN alone where no version is known."""

    def mark(self, client, path="/opendmtq/admin/server"):
        page = client.get(path).get_data(as_text=True)
        return re.search(r'<a class="logo".*?</a>', page).group(0), page

    def test_the_version_once_signed_in_alone(self):
        for version, shown in (("0.12.0", "v0.12.0"), ("0.12.0-abc1234", "v0.12.0")):
            with Install() as inst, mock.patch.dict(os.environ, {"OPENDMTQ_VERSION": version}):
                # The sign-in page: ADMIN, and the version nowhere on it.
                name, page = self.mark(inst.client, "/opendmtq/admin/login")
                self.assertIn('<span class="s">ADMIN</span>', name)
                self.assertNotIn("0.12.0", page)
                inst.sign_in()
                name, _ = self.mark(inst.client)
                self.assertIn(f'<span class="server-ver"><span>ADMIN</span><b>{shown}</b></span></a>', name)
                self.assertNotIn("abc1234", name)
                self.assertNotIn('class="s"', name)

    def test_admin_alone_where_no_version_is_known(self):
        with Install() as inst, mock.patch.dict(os.environ, {"OPENDMTQ_VERSION": ""}):
            inst.sign_in()
            name, _ = self.mark(inst.client)
            self.assertTrue(name.endswith('<span class="s">ADMIN</span></a>'), name)


class DashboardTilesTest(unittest.TestCase):
    def page(self, inst):
        inst.sign_in()
        return inst.client.get("/opendmtq/admin/").get_data(as_text=True)

    def tile(self, page, label):
        """The tile with this label: its big line and its small line, without markup."""
        at = page.index(f'<span class="lbl">{label}</span>')
        part = page[at:page.index("</section>", at)]
        part = part[:min(x for x in (part.find("</a>"), part.find("</div>")) if x > 0)]
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", part)).strip()

    def test_the_numbers(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [(1, 7, 100, "B", "N", "N", 800), (2, 7, 50, "C", "N", "N", 700), (1, 8, 9, "C", "N", "N", 1)])
            member_rows(admin.core.DB, [(7, "Sena", "a"), (8, "Yuna", "b")])
            con = sqlite3.connect(admin.core.DB)
            now = int(time.time())
            con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (?, 1, 1, 'A', 1, 0, ?)",
                            [(7, now - 60), (7, now - 3600), (8, now - 90000)])
            con.commit()
            con.close()
            page = self.page(inst)
            self.assertIn("Players 2 Records: 3", self.tile(page, "Players"))
            self.assertIn("Plays, last 24 h 2", self.tile(page, "Plays, last 24 h"))

    def test_the_plays_tile_leads_to_the_plays(self):
        # It used to lead to the request log, which lists no plays.
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            page = self.page(inst)
            at = page.index('<span class="lbl">Plays, last 24 h</span>')
            self.assertTrue(page[:at].rstrip().endswith('<a class="stat" href="/opendmtq/admin/logs?tab=plays">'))

    def test_the_newest_backup_is_a_backup_of_this_server(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            made = inst.path("backups/opendmtq-20200101-000000-admin.tar.gz")
            for name, age in (("opendmtq-20200101-000000-admin.tar.gz", 86400 * 30), ("zzz-notes.txt", 0), ("opendmtq-20991231-000000-uploaded.tar.gz", 0)):
                path = inst.path(f"backups/{name}")
                open(path, "w", encoding="utf-8").close()
                os.utime(path, (time.time() - age, time.time() - age))
            tile = self.tile(self.page(inst), "Backups")
            self.assertIn(os.path.basename(made), tile)

    def test_an_unreadable_backups_folder_does_not_take_the_page_down(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            inst.sign_in()
            real = os.listdir

            def listing(path="."):
                if path == admin.core.BACKUPS:
                    raise PermissionError(errno.EACCES, "no")
                return real(path)
            with mock.patch.object(admin.backups.os, "listdir", listing):
                self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 200)

    def test_an_unreadable_database_is_said_not_no_plays(self):
        with Install() as inst:
            with open(admin.core.DB, "wb") as f:
                f.write(b"no database" * 200)
            page = self.page(inst)
            self.assertIn("The game database cannot be read", page)
            self.assertNotIn("No plays yet", page)

    def test_a_problem_the_server_reports_is_not_silence(self):
        answer = {"ok": False, "database": True, "writable": False, "songs": 193, "patch": "1", "host": HOST}
        with Install() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: answer):
            old_game_database(admin.core.DB, [])
            page = self.page(inst)
            self.assertIn("It cannot write to its database", page)
            self.assertNotIn("is not answering", page)

    def test_the_health_page_s_503_is_an_answer(self):
        body = json.dumps({"ok": False, "database": False}).encode()
        error = urllib.error.HTTPError("http://x/", 503, "down", {}, io.BytesIO(body))
        saved = admin.core._health
        try:
            with mock.patch.object(admin.core.urllib.request, "urlopen", side_effect=error):
                self.assertEqual(admin.core.server_health(fresh=True)["database"], False)
        finally:
            admin.core._health = saved

    def test_an_app_for_another_address_is_a_problem(self):
        answer = {"ok": True, "database": True, "songs": 1, "patch": "1", "apk_matches_host": False}
        with Install() as inst, mock.patch.object(admin.core, "server_health", lambda fresh=False: answer):
            old_game_database(admin.core.DB, [])
            inst.app_for("10.0.0.1")
            self.assertIn("built for another address", self.page(inst))

    def test_english_counts_read_right_for_one(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [(1, 7, 100, "B", "N", "N", 800)])
            self.assertNotIn("1 records", self.page(inst))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OtherServersDataTest(unittest.TestCase):
    """A backup of another server's data, kept before a move replaced it with this server's (opendmtq-server-backup-<time>-
    before-replace.tar.gz): a kind of its own, never this server's newest backup (ADM-530; before, the Status page's
    Backups tile named it as the newest, the Backups page called it "Before a change", the daily backup counted its day
    from it, and the pruning took it in turn with this server's own)."""

    OWN = "opendmtq-server-backup-20261101-120000-admin.tar.gz"
    OTHER = "opendmtq-server-backup-20261201-181548-before-replace.tar.gz"

    def files(self, inst):
        """This server's own backup, two days old, and another server's data kept a minute ago."""
        now = time.time()
        for name, age in ((self.OWN, 2 * 86400), (self.OTHER, 60)):
            inst.write(f"backups/{name}", "x" * 2048)
            os.utime(inst.path(f"backups/{name}"), (now - age, now - age))

    def test_the_status_page_names_this_servers_own_and_the_backups_page_its_kind(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            self.files(inst)
            inst.sign_in()
            tile = DashboardTilesTest.tile(self, inst.client.get("/opendmtq/admin/").get_data(as_text=True), "Backups")
            self.assertIn(self.OWN, tile)
            self.assertNotIn(self.OTHER, tile)
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            row = page[page.rindex("<tr>", 0, page.index(f">{self.OTHER}<")):]
            self.assertIn(">Another server's data<", row[:row.index("</tr>")])
            inst.client.set_cookie("opendmtq_lang", "ko")
            self.assertIn(">다른 서버의 데이터<", inst.client.get("/opendmtq/admin/backups").get_data(as_text=True))
            # The API names it so too.
            kinds = {f["name"]: admin.api.backup_view(f)["kind"] for f in admin.backups.listing()}
            self.assertEqual(kinds, {self.OWN: "hand", self.OTHER: "other_server"})

    def test_the_daily_backup_counts_its_day_from_this_servers_own(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            self.files(inst)
            # This server's own newest is two days old, and its data changed since: the day's backup is due now.
            self.assertIsNone(admin.backups.dailies(admin.backups.listing())[1])
            made = admin.backups.auto_backup_once()
            self.assertIsNotNone(made)
            self.assertTrue(made.endswith("-auto.tar.gz"), made)

    def test_the_pruning_keeps_it_until_it_is_deleted_by_hand(self):
        own = [f"opendmtq-server-backup-202611{d:02d}-120000-admin.tar.gz" for d in range(1, 31)]
        stay = [self.OTHER, *(f"opendmtq-server-backup-2025{m:02d}{d:02d}-120000-uploaded.tar.gz" for m in (1, 2) for d in range(1, 21))]
        self.assertEqual(server_data.old_backups(own + stay), [])
        self.assertEqual(server_data.old_backups([*own, "opendmtq-server-backup-20261201-120000-manual.tar.gz", *stay]), own[:1])

    def test_each_kind_is_counted_alone(self):
        # ADM-661: thirty-five players reset in an evening push out the oldest of the backups made before a reset, and nothing else: not
        # the day's, not the owner's own, not the only way back to the release before (before, the thirty newest of all stayed).
        name = lambda day, why, at=120000: f"opendmtq-server-backup-202611{day:02d}-{at:06d}-{why}.tar.gz"
        resets = [name(20, "before-player-reset" if n % 2 else "before-player-game-reset", 200000 + n) for n in range(34)]
        resets.append(name(20, "before-delete", 210000))
        update = name(1, "update-from-0.13.0")
        others = [update, name(2, "admin"), name(2, "manual"), name(3, "stop"), *(name(d, "auto") for d in range(10, 17))]
        self.assertEqual(server_data.old_backups(resets + others), resets[:5])
        # A start that fails and is tried again: the first backup of the update stays, as the tables were before any of it.
        tries = [name(2, "update-from-0.13.0", 120000 + n) for n in range(40)]
        self.assertEqual(server_data.old_backups([update, *tries]), tries[:10])
        self.assertEqual(server_data.old_backups([update, *(t.replace("0.13.0", "0.14.0") for t in tries)]),
                         [update, *(t.replace("0.13.0", "0.14.0") for t in tries[1:10])])

    def test_a_backup_just_made_stays_whatever_the_clock_says(self):
        # A server PC that starts with its clock years back: the backup it makes is the oldest by its name.
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            os.makedirs(admin.core.BACKUPS, exist_ok=True)
            for d in range(1, 31):
                inst.write(f"backups/opendmtq-server-backup-209911{d:02d}-120000-admin.tar.gz", "x")
            made = admin.backups.make_backup("admin")
            self.assertIn(made, os.listdir(admin.core.BACKUPS))

    def test_the_figures_count_this_servers_own(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, at in ((self.OWN, 1000), (self.OTHER, 2000)):
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(b"x" * 10)
                os.utime(os.path.join(folder, name), (at, at))
            self.assertEqual(admin.metrics._newest_backups(folder), {"hand": (1000, 10)})


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PagesThatCannotWorkSaySoTest(unittest.TestCase):
    def test_no_database_gives_the_admin_s_own_page(self):
        with Install(database=False) as inst:
            inst.sign_in()
            inst.client.get("/opendmtq/admin/lang?to=ko")
            r = inst.client.get("/opendmtq/admin/players")
            self.assertEqual(r.status_code, 503)
            page = r.get_data(as_text=True)
            self.assertIn('class="bar"', page)
            self.assertIn("데이터베이스를 읽을 수 없습니다", page)

    def test_no_game_data_is_said_on_the_songs_page(self):
        # Without the client data the game cannot start: the page says how it comes, instead of failing.
        with Install() as inst, mock.patch.object(admin.songs, "has_game_data", return_value=False):
            inst.sign_in()
            r = inst.client.get("/opendmtq/admin/songs")
            self.assertEqual(r.status_code, 200)
            self.assertIn("No client data yet", r.get_data(as_text=True))

    def test_no_songs_yet_is_said_on_the_songs_page(self):
        # The client data without songs is a server that works: the page says how songs come, as a note, not an error.
        with Install() as inst, mock.patch.object(admin.songs, "has_game_data", return_value=True), \
                mock.patch.object(admin.songs, "base_song_list", return_value=[]):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/songs").get_data(as_text=True)
            self.assertIn('class="flash note"', page)
            self.assertIn("No songs yet", page)

    def test_hiding_a_song_that_does_not_exist_changes_nothing(self):
        with Install() as inst, mock.patch.object(admin.songs, "base_song_list", return_value=[]), mock.patch.object(admin.songs, "rebuild"):
            csrf = page_token(inst)
            inst.client.post("/opendmtq/admin/songs", data={"csrf": csrf, "action": "hide", "song_id": "987654"})
            self.assertFalse(os.path.exists(inst.path("custom/hidden.json")))
            self.assertIn("There is no song 987654", inst.client.get("/opendmtq/admin/songs").get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SongPlaysTest(unittest.TestCase):
    """The songs page's plays: a song's charts count together over the last 30 days, with when it was last played at all."""

    def test_plays_count_by_song_and_an_unplayed_one_has_a_dash(self):
        with Install() as inst, mock.patch.object(admin.songs, "CONTENT", inst.path("content")), \
                mock.patch.object(admin.songs, "has_game_data", return_value=True):
            # Three songs: one with two charts, one played only before the 30 days, one never.
            listed = [{"song_id": 1, "name": "paperplanes", "full_name": "Paper Planes", "song_patterns": [
                          {"pattern_id": 11, "line": 3, "signature": 0, "difficulty": 1}, {"pattern_id": 12, "line": 5, "signature": 2, "difficulty": 5}]},
                      {"song_id": 2, "name": "neonrain", "full_name": "Neon Rain", "song_patterns": [{"pattern_id": 21, "line": 3, "signature": 1, "difficulty": 3}]},
                      {"song_id": 3, "name": "quiet", "full_name": "Quiet", "song_patterns": [{"pattern_id": 31, "line": 3, "signature": 1, "difficulty": 3}]}]
            os.makedirs(inst.path("content"))
            inst.write("content/songs.json", json.dumps(listed))
            old_game_database(admin.core.DB, [])
            con = sqlite3.connect(admin.core.DB)
            now = time.time()
            con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (7, ?, 1, 'A', 900, 0, ?)",
                            [(11, now - 3600), (12, now - 7200), (12, now - 86400), (21, now - 40 * 86400)])
            con.commit()
            con.close()
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/songs").get_data(as_text=True)
            # Each row's song and the plays its cell sorts by.
            counts = dict(re.findall(r'song\.php\?id=(\d+)">[^<]*</a>.*?data-v="(\d+)"', page, re.S))
            self.assertEqual(counts, {"1": "3", "2": "0", "3": "0"})
            # The one played before the 30 days says when; the most played has the full bar.
            self.assertIn("played 1 mo ago", page)
            self.assertIn('<i style="width: 100.0%"></i>', page)
            # Never played: a dash, no bar.
            self.assertEqual(page.count('<span class="plays-none">'), 1)
            # The search finds what a row shows (title, artist, the number in #), not the song's name inside the game.
            self.assertIn('data-k="paper planes " data-n="1"', page)
            self.assertNotIn("paperplanes", re.sub(r'href="[^"]*"|src="[^"]*"', "", page))


class PlaysTabTest(unittest.TestCase):
    """The Logs page's Plays tab: what it narrows by, and the file."""

    @staticmethod
    def at(text):
        return int(datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp())

    def server(self, inst, plays):
        """A server with these plays: (player, chart, score, judgement, when as text)."""
        old_game_database(admin.core.DB, [])
        member_rows(admin.core.DB, [(7, "Sena", "a"), (8, "=Yuna", "b"), (9, "Twin", "c"), (10, "Twin", "d"), (11, 'Q"uote', "e"), (12, "Idle", "f")])
        inst.write("custom/songList.json", json.dumps([
            {"name": "Paper Planes", "song_patterns": [{"pattern_id": 1, "line": 3, "signature": 0, "difficulty": 1}]},
            {"name": "-Neon Rain", "song_patterns": [{"pattern_id": 2, "line": 5, "signature": 2, "difficulty": 5}]}]))
        con = sqlite3.connect(admin.core.DB)
        con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (?, ?, ?, 'A', ?, ?, ?)",
                        [(who, chart, score, judgement, 1 if score == 777 else 0, self.at(when)) for who, chart, score, judgement, when in plays])
        con.commit()
        con.close()
        inst.sign_in()

    @staticmethod
    def page(inst, query=""):
        return inst.client.get(f"/opendmtq/admin/logs?tab=plays&{query}").get_data(as_text=True)

    @staticmethod
    def total(page):
        return int(re.search(r'<h2>Plays <span class="meta-inline">(\d+)</span>', page).group(1))

    @staticmethod
    def names(page):
        return re.findall(r'<td class="primary"><a [^>]*>([^<]*)</a>', page)

    @staticmethod
    def rows(page):
        """How many plays the page lists: each row has its time."""
        return page.count('class="date">')

    # Around the first of October, a second to each side of it.
    EDGES = [(7, 1, 1, 900, "2026-09-30 23:59:59"), (7, 1, 2, 900, "2026-10-01 00:00:00"), (7, 1, 3, 900, "2026-10-01 23:59:59"), (7, 1, 4, 900, "2026-10-02 00:00:00")]

    def test_a_player_narrows_it_to_theirs(self):
        with Install() as inst:
            self.server(inst, [(7, 1, 1, 900, "2026-10-01 10:00:00"), (9, 1, 2, 900, "2026-10-01 11:00:00"), (9, 2, 3, 900, "2026-10-01 12:00:00")])
            page = self.page(inst, "player=9")
            self.assertEqual(self.total(page), 2)
            # Their name once over the list, and in no row: every row is theirs.
            self.assertIn("Plays of Twin", page)
            self.assertEqual(self.names(page), [])
            self.assertEqual(self.rows(page), 2)
            # The form says who is picked.
            self.assertIn('<option value="9" selected>', page)

    def test_the_list_is_those_with_plays_told_apart_when_they_share_a_name(self):
        with Install() as inst:
            self.server(inst, [(7, 1, 1, 900, "2026-10-01 10:00:00"), (9, 1, 2, 900, "2026-10-01 11:00:00"), (10, 1, 3, 900, "2026-10-01 12:00:00")])
            options = re.findall(r'<option value="(\d*)"[^>]*>([^<]*)</option>', self.page(inst))
            self.assertEqual(options, [("", "Any player"), ("7", "Sena"), ("9", "Twin (9)"), ("10", "Twin (10)")])

    def test_a_day_counts_whole_on_both_ends(self):
        with Install() as inst:
            self.server(inst, self.EDGES)
            self.assertEqual(self.total(self.page(inst, "from=2026-10-01&to=2026-10-01")), 2)
            self.assertEqual(self.total(self.page(inst, "from=2026-10-01")), 3)
            self.assertEqual(self.total(self.page(inst, "to=2026-10-01")), 3)

    def test_days_the_wrong_way_round_are_taken_as_meant(self):
        with Install() as inst:
            self.server(inst, self.EDGES)
            page = self.page(inst, "from=2026-10-02&to=2026-10-01")
            self.assertEqual(self.total(page), 3)
            # And the form shows them the right way round.
            self.assertIn('name="from" value="2026-10-01"', page)
            self.assertIn('name="to" value="2026-10-02"', page)

    def test_what_cannot_be_read_counts_as_not_given(self):
        with Install() as inst:
            self.server(inst, self.EDGES)
            for query in ("from=2026-13-45", "to=nonsense", "from=0001-01-01", "to=9999-12-31", "player=abc", "player=-1", "player=999", "player=12", "page=x", "page=-3"):
                with self.subTest(query):
                    r = inst.client.get(f"/opendmtq/admin/logs?tab=plays&{query}")
                    self.assertEqual(r.status_code, 200)
                    self.assertEqual(self.total(r.get_data(as_text=True)), 4)

    def test_a_word_goes_with_the_rest_and_stays_as_typed(self):
        with Install() as inst:
            self.server(inst, [(7, 1, 1, 900, "2026-10-01 10:00:00"), (7, 2, 2, 900, "2026-10-01 11:00:00"), (9, 1, 3, 900, "2026-10-01 12:00:00"), (7, 1, 4, 900, "2026-11-01 12:00:00")])
            page = self.page(inst, "q=PAPER&player=7&to=2026-10-31")
            self.assertEqual(self.total(page), 1)
            self.assertIn('value="PAPER"', page)

    def test_the_other_pages_and_the_file_keep_the_filter(self):
        with Install() as inst:
            self.server(inst, [(7, 1, n, 900, f"2026-10-01 10:{n // 60:02d}:{n % 60:02d}") for n in range(120)] + [(9, 1, 1, 900, "2026-10-01 11:00:00")])
            page = self.page(inst, "player=7&from=2026-10-01")
            self.assertEqual(self.total(page), 120)
            links = re.findall(r'href="(/opendmtq/admin/logs\?[^"]*)"', page.replace("&amp;", "&"))
            older = next(link for link in links if "page=2" in link)
            the_file = next(link for link in links if "csv=1" in link)
            for link in (older, the_file):
                self.assertIn("player=7", link)
                self.assertIn("from=2026-10-01", link)
            next_page = inst.client.get(older).get_data(as_text=True)
            self.assertEqual(self.total(next_page), 120)
            self.assertIn("Plays of Sena", next_page)
            self.assertEqual(self.rows(next_page), min(admin.logs.PLAYS_PAGE, 120 - admin.logs.PLAYS_PAGE))
            self.assertEqual(inst.client.get(the_file).get_data(as_text=True).count("Twin"), 0)

    def test_a_page_past_the_end_is_the_last_page(self):
        with Install() as inst:
            self.server(inst, [(7, 1, n, 900, f"2026-10-01 10:{n // 60:02d}:{n % 60:02d}") for n in range(120)])
            r = inst.client.get("/opendmtq/admin/logs?tab=plays&player=7&page=99")
            self.assertEqual(r.status_code, 302)
            self.assertIn("page=3", r.headers["Location"])
            self.assertIn("player=7", r.headers["Location"])
            self.assertEqual(self.rows(inst.client.get(r.headers["Location"]).get_data(as_text=True)), 20)

    def test_the_summary_counts_all_that_the_filter_found(self):
        with Install() as inst:
            # Three plays by two players over two days, one a new record (777), and one in June: counted by the database,
            # and, with a word to search for (every chart's name has LINE), added up as the plays are matched.
            self.server(inst, [(7, 1, 777, 900, "2026-10-01 10:00:00"), (7, 2, 5, 800, "2026-10-01 11:00:00"), (9, 1, 6, 700, "2026-10-02 12:00:00"),
                               (9, 1, 8, 700, "2026-06-02 12:00:00")])
            for query in ("from=2026-10-01&to=2026-10-02", "q=line&from=2026-10-01&to=2026-10-02"):
                with self.subTest(query):
                    page = self.page(inst, query)
                    figures = dict(re.findall(r"<dt>([^<]+)</dt><dd>([^<]+)</dd>", page))
                    self.assertEqual(figures, {"Plays": "3", "New records": "1", "Average accuracy": "80.0%", "Players": "2"})
                    # A column for each of the two days asked for, saying what it counts.
                    self.assertIn('data-tip="Plays on 2026-10-01: 2"', page)
                    self.assertIn('data-tip="Plays on 2026-10-02: 1"', page)
                    self.assertIn("Plays per day", page)
            # Plays over more than three months: a column is a week, from its Monday.
            page = self.page(inst, "from=2026-06-01&to=2026-10-02")
            self.assertIn("Plays per week", page)
            self.assertIn('data-tip="Plays in the week of 2026-09-28: 3"', page)
            self.assertIn('data-tip="Plays in the week of 2026-06-01: 1"', page)
            # Years asked for around them: the chart runs from the first play to today, not over the empty years.
            page = self.page(inst, "from=2020-01-01&to=2030-12-31")
            self.assertIn('data-tip="Plays in the week of 2026-06-01: 1"', page)
            self.assertNotRegex(page, r'data-tip="Plays in the week of (20[01]|202[0-5]|2026-0[1-5]|202[7-9]|2030)')
            # One player: no count of players.
            self.assertNotIn("<dt>Players</dt>", self.page(inst, "player=7"))

    def test_the_file_is_everything_the_filter_leaves_not_one_page(self):
        with Install() as inst:
            self.server(inst, [(7, 1, n, 958, f"2026-10-01 10:{n // 60:02d}:{n % 60:02d}") for n in range(120)] + [(9, 1, 1, 900, "2026-10-01 11:00:00")])
            r = inst.client.get("/opendmtq/admin/logs?tab=plays&csv=1&player=7")
            self.assertEqual(r.mimetype, "text/csv")
            # The file's name says what it holds.
            self.assertIn("opendmtq-server-plays-player7.csv", r.headers["Content-Disposition"])
            text = r.get_data(as_text=True)
            # The mark that tells a spreadsheet on Windows this is UTF-8.
            self.assertTrue(text.startswith("﻿"))
            rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
            self.assertEqual(rows[0], ["time", "player_id", "player", "song", "chart", "score", "grade", "accuracy", "new_record", "keys"])
            self.assertEqual(len(rows), 121)
            # Newest first, as on the page, accuracy as a percentage; played by touch.
            self.assertEqual(rows[1], ["2026-10-01 10:01:59", "7", "Sena", "Paper Planes", "2LINE Easy 1", "119", "A", "95.8", "0", "0"])

    def test_nothing_in_the_file_is_read_as_a_formula(self):
        with Install() as inst:
            self.server(inst, [(8, 2, 777, 900, "2026-10-01 10:00:00"), (11, 1, 1, 900, "2026-10-01 09:00:00")])
            rows = list(csv.reader(io.StringIO(inst.client.get("/opendmtq/admin/logs?tab=plays&csv=1").get_data(as_text=True).lstrip("﻿"))))
            self.assertEqual(rows[1][2:4], ["'=Yuna", "'-Neon Rain"])
            # A new record, by touch.
            self.assertEqual(rows[1][-2:], ["1", "0"])
            # A quote in a name stays in its field.
            self.assertEqual(rows[2][2], 'Q"uote')

    def test_a_play_with_the_keyboard_is_marked_on_the_tab_on_the_status_page_and_in_the_file(self):
        # The PC client's player says a play was made with the keyboard (its save's X-OpenDMTQ-Keys header), and the game
        # server keeps that with the play (PlayLog's keys). The Plays tab and the status page's newest plays mark that play's
        # score with the site's keyboard, its words as its title; the file has the mark as its last column, 1 or 0.
        with Install() as inst:
            self.server(inst, [(7, 1, 101, 900, "2026-10-01 10:00:00"), (9, 2, 202, 900, "2026-10-01 11:00:00")])
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("UPDATE PlayLog SET keys = 1 WHERE score = 202")
            for path in ("/opendmtq/admin/logs?tab=plays", "/opendmtq/admin/"):
                with self.subTest(path):
                    page = inst.client.get(path).get_data(as_text=True)
                    # Each row of plays, by its score: only the keyboard's has the mark.
                    rows = {score: row for row in re.findall(r"<tr>(.*?)</tr>", page, re.S)
                            for score in re.findall(r">(101|202)</td>", row)}
                    self.assertEqual({score: 'class="keys-mark"' in row for score, row in rows.items()}, {"101": False, "202": True})
                    self.assertIn('class="keys-mark" role="img" aria-label="Keyboard play" data-tip="Keyboard play" tabindex="0"', rows["202"])
            rows = list(csv.reader(io.StringIO(inst.client.get("/opendmtq/admin/logs?tab=plays&csv=1").get_data(as_text=True).lstrip("\ufeff"))))
            self.assertEqual([(row[5], row[-1]) for row in rows], [("score", "keys"), ("202", "1"), ("101", "0")])

    def test_a_database_the_server_has_not_brought_up_to_date_lists_every_play_as_by_touch(self):
        # A database from before the keyboard's column, as the server's start brings it up to date (setup-db.php, which the
        # admin service runs at its start too): the pages that list plays list them all the same, none of them marked.
        with Install(database=False) as inst:
            old_game_database(admin.core.DB, [(1, 7, 101, "A", "N", "N", 900)])
            member_rows(admin.core.DB, [(7, "Sena", "a")])
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("CREATE TABLE PlayLog (id INTEGER PRIMARY KEY, user_id INTEGER, pattern_id INTEGER, score INTEGER, "
                            "grade TEXT, judgement INTEGER, is_record INTEGER, played_at INTEGER)")
                con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (7, 1, 101, 'A', 900, 1, ?)",
                            (int(time.time()) - 60,))
            admin_db.migrate(admin.core.DB)
            inst.sign_in()
            for path in ("/opendmtq/admin/logs?tab=plays", "/opendmtq/admin/"):
                with self.subTest(path):
                    r = inst.client.get(path)
                    page = r.get_data(as_text=True)
                    self.assertEqual(r.status_code, 200)
                    self.assertIn(">101</td>", page)
                    self.assertNotIn('class="keys-mark"', page)
            rows = list(csv.reader(io.StringIO(inst.client.get("/opendmtq/admin/logs?tab=plays&csv=1").get_data(as_text=True).lstrip("\ufeff"))))
            self.assertEqual([(row[5], row[-1]) for row in rows], [("score", "keys"), ("101", "0")])

    def test_a_filter_that_leaves_nothing_says_so_and_offers_the_way_back(self):
        with Install() as inst:
            self.server(inst, self.EDGES)
            page = self.page(inst, "q=nobody")
            self.assertIn("Nothing logged for this filter.", page)
            self.assertIn("Clear filter", page)
            self.assertNotIn("csv=1", page)

    def test_a_server_without_plays_has_nothing_to_narrow(self):
        with Install() as inst:
            self.server(inst, [])
            page = self.page(inst)
            self.assertIn("No plays yet", page)
            self.assertNotIn("plays-filters", page)
            self.assertNotIn("csv=1", page)

    def test_an_unreadable_database_is_said_not_no_plays(self):
        with Install() as inst:
            inst.sign_in()
            with open(admin.core.DB, "wb") as f:
                f.write(b"no database" * 200)
            page = self.page(inst)
            self.assertIn("Database not readable", page)
            self.assertNotIn("No plays yet", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AccountLinkTest(unittest.TestCase):
    """An account linked to the game player it is: picked when it is made, changed or taken away later."""

    @staticmethod
    def server(inst):
        old_game_database(admin.core.DB, [])
        member_rows(admin.core.DB, [(7, "Sena", "a"), (9, "Twin", "c"), (10, "Twin", "d")])
        inst.sign_in()

    @staticmethod
    def post(inst, **fields):
        data = {"csrf": page_token(inst), **fields}
        return inst.client.post("/opendmtq/admin/accounts", data=data, follow_redirects=True).get_data(as_text=True)

    def test_a_player_picked_when_made_then_changed_then_taken_away(self):
        with Install() as inst:
            self.server(inst)
            self.post(inst, action="create", name="sena", password="hunter22", password2="hunter22", player="7")
            self.assertEqual(AccountsTest.row("sena")["guid"], 7)
            # The page lists every player, two with one name told apart, and shows whom the account is.
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertIn(">Twin (9)</option>", page)
            self.assertIn('<option value="7" selected>Sena</option>', page)
            page = self.post(inst, action="link", name="sena", player="9")
            self.assertEqual(AccountsTest.row("sena")["guid"], 9)
            self.assertIn("“sena” is linked to “Twin (9)”.", page)
            page = self.post(inst, action="link", name="sena", player="")
            self.assertIsNone(AccountsTest.row("sena")["guid"])
            self.assertIn("“sena” is no longer linked to a player.", page)

    def test_the_players_are_sent_once_whatever_the_number_of_accounts(self):
        # Each row's list comes from one template on the page (admin.js): the page grows as accounts plus players, not as
        # accounts times players. A row is sent with the player it is now, or none.
        with Install() as inst:
            self.server(inst)
            for n in range(6):
                self.post(inst, action="create", name=f"friend{n}", password="hunter22", password2="hunter22", player="7" if n == 0 else "")
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertEqual(page.count('<template id="player-choice">'), 1)
            rows = re.findall(r'<select class="input" name="player" data-choice="player-choice"[^>]*>(.*?)</select>', page)
            self.assertEqual(rows, ['<option value="7" selected>Sena</option>'] + ['<option value="" selected>Not linked</option>'] * 5)
            # The new account's own list and the template: the three players twice, whatever the number of rows.
            self.assertEqual(page.count(">Twin (9)</option>"), 2)
            # A link to a player since deleted reads as none, as it did.
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("DELETE FROM Member WHERE id = 7")
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertNotIn('<option value="7" selected>', page)

    def test_the_lists_name_each_player_with_their_device_and_last_play(self):
        # Every new player is NewUser: the lists an account is linked from (the form's, each row's, the API's) carry each
        # player's kind of device, as the platform's login noted it last (PlayerDevice, server/game/src/device.php), and
        # their last play (ADM-254).
        with Install() as inst:
            self.server(inst)
            now = int(time.time())
            with sqlite3.connect(admin.core.DB) as con:
                con.execute("UPDATE Member SET puid = CAST(id AS TEXT)")
                # Sena on a phone, then on the PC client: the newest login's kind. Twin (9) on a phone, never played.
                con.executemany("INSERT INTO PlayerDevice (puid, kind, at) VALUES (?, ?, ?)", [("7", "android", now - 7200), ("9", "android", now - 50)])
                con.execute("INSERT OR REPLACE INTO PlayerDevice (puid, kind, at) VALUES ('7', 'pc', ?)", (now - 60,))
                con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (7, 1, 1, 'A', 900, 1, ?)",
                                [(now - 3 * 86400,), (now - 3 * 3600,)])
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertIn('<option value="7" data-name="Sena" data-long="Sena · PC · last played 3 h ago">Sena</option>', page)
            self.assertIn('<option value="9" data-name="Twin (9)" data-long="Twin (9) · Android · no plays yet">Twin (9)</option>', page)
            self.assertIn('<option value="10" data-name="Twin (10)" data-long="Twin (10) · no plays yet">Twin (10)</option>', page)
            inst.client.set_cookie("opendmtq_lang", "ko")
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertIn('data-long="Sena · PC · 최근 플레이 3시간 전"', page)
            self.assertIn('data-long="Twin (9) · Android · 플레이 기록 없음"', page)
            # The API's list (GET /accounts), as its route answers it.
            with admin.app.test_request_context():
                listed = {p["id"]: p for p in admin.api.accounts_list({})["players"]}
            self.assertEqual((listed[7]["device"], listed[7]["last_play"], listed[9]["device"], listed[9]["last_play"], listed[10]["device"]),
                             ("pc", now - 3 * 3600, "android", None, None))

    def test_a_player_there_is_not_is_refused(self):
        with Install() as inst:
            self.server(inst)
            self.assertIn("No such player.", self.post(inst, action="create", name="nobody", password="hunter22", password2="hunter22", player="999"))
            self.assertIsNone(AccountsTest.row("nobody"))
            self.post(inst, action="create", name="sena", password="hunter22", password2="hunter22", player="7")
            self.assertIn("No such player.", self.post(inst, action="link", name="sena", player="abc"))
            self.assertEqual(AccountsTest.row("sena")["guid"], 7)

    def test_a_table_from_before_the_link_gets_its_column(self):
        # A database from before the link, brought up to date by the server's start (its runner, which the admin service
        # runs at its start too, and a restore on the backup's database): its older table gets the column.
        with Install(database=False) as inst:
            self.server(inst)
            con = sqlite3.connect(admin.core.DB)
            con.execute("DROP TABLE IF EXISTS SiteUser")
            con.execute("""CREATE TABLE SiteUser (name TEXT PRIMARY KEY COLLATE NOCASE, pass TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
                           admin INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, signed_in_at INTEGER, off INTEGER NOT NULL DEFAULT 0)""")
            con.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES ('old', 'x', 1)")
            con.commit()
            con.close()
            admin_db.migrate(admin.core.DB)
            # Signed in again, as after a start: the start's migrations come before anyone signs in, and they make the
            # server's keys in the database (a sign-in from before them is to one made in passing).
            inst.sign_in()
            self.assertEqual(inst.client.get("/opendmtq/admin/accounts").status_code, 200)
            self.assertIsNone(AccountsTest.row("old")["guid"])
            self.post(inst, action="link", name="old", player="7")
            self.assertEqual(AccountsTest.row("old")["guid"], 7)


class AccountsTest(unittest.TestCase):
    """The site's accounts: made on the Accounts page and nowhere else; an ID and a password to sign in with."""

    @staticmethod
    def server(inst):
        old_game_database(admin.core.DB, [])
        inst.sign_in()

    @staticmethod
    def make(inst, **fields):
        """The Accounts page's form; the page it leads to."""
        csrf = page_token(inst)
        data = {"csrf": csrf, "action": "create", "name": "", "password": "", "note": "", **fields}
        # A typed password is typed twice, as the form asks, unless the test says otherwise.
        data.setdefault("password2", data["password"])
        return inst.client.post("/opendmtq/admin/accounts", data=data, follow_redirects=True).get_data(as_text=True)

    @staticmethod
    def act(inst, action, name):
        csrf = page_token(inst)
        return inst.client.post("/opendmtq/admin/accounts", data={"csrf": csrf, "action": action, "name": name}, follow_redirects=True).get_data(as_text=True)

    @staticmethod
    def row(name):
        con = sqlite3.connect(admin.core.DB)
        con.row_factory = sqlite3.Row
        try:
            return con.execute("SELECT * FROM SiteUser WHERE name = ?", (name,)).fetchone()
        finally:
            con.close()

    def test_a_password_is_kept_as_the_site_checks_it(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="Sena", password="hunter22", note="Sena's phone")
            kind, rounds, salt, digest = self.row("Sena")["pass"].split("$")
            # PBKDF2-SHA256 as PHP's hash_pbkdf2 computes it (server/portal/lib.php: site_pass_ok).
            self.assertEqual((kind, int(rounds)), ("pbkdf2_sha256", admin.auth.ACCOUNT_ROUNDS))
            self.assertEqual(hashlib.pbkdf2_hmac("sha256", b"hunter22", bytes.fromhex(salt), int(rounds)).hex(), digest)
            self.assertTrue(admin.auth.account_pass_ok(self.row("Sena")["pass"], "hunter22"))
            self.assertFalse(admin.auth.account_pass_ok(self.row("Sena")["pass"], "hunter23"))

    def test_an_empty_password_field_makes_one_and_it_shows_once(self):
        with Install() as inst:
            self.server(inst)
            page = self.make(inst, name="yuna")
            shown = re.search(r"<code>([a-z2-9]{10})</code>", page)
            self.assertTrue(shown, page[:400])
            self.assertTrue(admin.auth.account_pass_ok(self.row("yuna")["pass"], shown.group(1)))
            # The message to send has the ID and the password; the next page has neither.
            self.assertIn("ID: yuna", page)
            self.assertNotIn(shown.group(1), inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True))

    def test_a_typed_password_has_to_be_typed_the_same_twice(self):
        with Install() as inst:
            self.server(inst)
            self.assertIn("The two passwords are not the same.", self.make(inst, name="sena", password="hunter22", password2="hunter23"))
            self.assertIsNone(self.row("sena"))
            self.make(inst, name="sena", password="hunter22", password2="hunter22")
            self.assertTrue(admin.auth.account_pass_ok(self.row("sena")["pass"], "hunter22"))

    def test_what_cannot_be_an_id_or_a_password_is_refused(self):
        with Install() as inst:
            self.server(inst)
            self.assertIn("An ID is 3 to 20", self.make(inst, name="a b"))
            self.assertIn("An ID is 3 to 20", self.make(inst, name="민호"))
            self.assertIn("A password is 6 to 64", self.make(inst, name="short", password="12345"))
            # With admin rights a typed password is 10 at least: it opens these pages, and the site's sign-in takes it too.
            self.assertIn("With admin rights a password is 10 to 64", self.make(inst, name="helper", password="hunter222", admin="1"))
            self.assertIsNone(self.row("helper"))
            self.make(inst, name="Sena", password="hunter22")
            # The same ID in other letters, and the owner's own ID, are taken.
            self.assertIn("is taken", self.make(inst, name="SENA", password="hunter22"))
            self.assertIn("is taken", self.make(inst, name="Admin", password="hunter22"))
            con = sqlite3.connect(admin.core.DB)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM SiteUser").fetchone()[0], 1)
            con.close()

    def test_admin_rights_open_these_pages_and_a_site_account_does_not(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="helper", password="hunter2222", admin="1")
            self.make(inst, name="friend", password="hunter22")
            other = admin.app.test_client()
            self.assertEqual(other.post("/opendmtq/admin/login", data={"name": "friend", "password": "hunter22"}).status_code, 200)
            self.assertEqual(other.post("/opendmtq/admin/login", data={"name": "HELPER", "password": "hunter2222"}).status_code, 302)
            self.assertEqual(other.get("/opendmtq/admin/players").status_code, 200)
            self.assertIsNotNone(self.row("helper")["signed_in_at"])

    def test_a_new_password_or_switching_off_ends_an_admins_session(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="helper", password="hunter2222", admin="1")
            other = admin.app.test_client()
            other.post("/opendmtq/admin/login", data={"name": "helper", "password": "hunter2222"})
            self.act(inst, "password", "helper")
            self.assertEqual(other.get("/opendmtq/admin/players").status_code, 302)
            # A new password: the old one no longer signs in.
            self.assertEqual(other.post("/opendmtq/admin/login", data={"name": "helper", "password": "hunter2222"}).status_code, 200)
            # Switched off: an admin signed in with it is out at the next page.
            self.make(inst, name="second", password="hunter2222", admin="1")
            third = admin.app.test_client()
            third.post("/opendmtq/admin/login", data={"name": "second", "password": "hunter2222"})
            self.assertEqual(third.get("/opendmtq/admin/players").status_code, 200)
            self.act(inst, "off", "second")
            self.assertEqual(self.row("second")["off"], 1)
            self.assertEqual(third.get("/opendmtq/admin/players").status_code, 302)
            self.act(inst, "on", "second")
            self.act(inst, "delete", "second")
            self.assertIsNone(self.row("second"))

    def test_an_admin_keeps_their_sign_in_with_a_new_password_and_cannot_lock_themselves_out(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="helper", password="hunter2222", admin="1")
            other = admin.app.test_client()
            other.post("/opendmtq/admin/login", data={"name": "helper", "password": "hunter2222"})
            token = lambda: other.get("/opendmtq/admin/accounts").get_data(as_text=True).split('name="csrf" value="')[1].split('"')[0]
            # Their own new password: shown, and they stay signed in with it.
            page = other.post("/opendmtq/admin/accounts", data={"csrf": token(), "action": "password", "name": "HELPER"}, follow_redirects=True).get_data(as_text=True)
            shown = re.search(r"<code>([a-z2-9]{10})</code>", page)
            self.assertTrue(shown and admin.auth.account_pass_ok(self.row("helper")["pass"], shown.group(1)), page[:300])
            self.assertEqual(other.get("/opendmtq/admin/players").status_code, 200)
            # Disabling, deleting or taking away their own rights: refused, and nothing changes.
            for action in ("off", "delete", "player"):
                page = other.post("/opendmtq/admin/accounts", data={"csrf": token(), "action": action, "name": "helper"}, follow_redirects=True).get_data(as_text=True)
                self.assertIn("You are signed in with “helper”", page, action)
            row = self.row("helper")
            self.assertEqual((row["off"], row["admin"]), (0, 1))

    def test_rights_can_be_given_and_taken_away(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="friend", password="hunter22")
            self.act(inst, "admin", "friend")
            self.assertEqual(self.row("friend")["admin"], 1)
            other = admin.app.test_client()
            self.assertEqual(other.post("/opendmtq/admin/login", data={"name": "friend", "password": "hunter22"}).status_code, 302)
            self.act(inst, "player", "friend")
            self.assertEqual(self.row("friend")["admin"], 0)
            # Without the rights, the next page is the sign-in, which says why.
            r = other.get("/opendmtq/admin/players", follow_redirects=True)
            self.assertIn("Signed out: your account was changed.", r.get_data(as_text=True))
            page = inst.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            self.assertIn("Gave admin rights", page)
            self.assertIn("Removed admin rights", page)

    def test_the_owner_signs_in_without_the_database(self):
        with Install() as inst:
            with open(admin.core.DB, "wb") as f:
                f.write(b"no database" * 200)
            self.assertEqual(inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"}).status_code, 302)
            self.assertEqual(inst.client.get("/opendmtq/admin/backups").status_code, 200)

    def test_the_log_of_changes_says_what_was_done_and_nothing_twice(self):
        with Install() as inst:
            self.server(inst)
            self.make(inst, name="Sena", password="hunter22")
            self.act(inst, "off", "Sena")
            self.act(inst, "off", "Sena")
            self.act(inst, "password", "Sena")
            self.act(inst, "delete", "Sena")
            page = inst.client.get("/opendmtq/admin/logs?tab=changes").get_data(as_text=True)
            for words in ("Made an account", "Disabled an account", "Made a new password", "Deleted an account"):
                self.assertIn(words, page)
            self.assertEqual(page.count("Disabled an account"), 1)

    def test_with_no_account_the_status_page_leads_to_the_setups_players_step(self):
        from opendmtq_tools.admin import setup
        # Everything else in place: the game's files and the app for this address.
        done = mock.patch.multiple(setup, has_base_apk=lambda: True, app_ready=lambda: True)
        with Install() as inst, done, mock.patch.object(admin.songs, "has_game_data", lambda: True):
            self.server(inst)
            page = inst.client.get("/opendmtq/admin/").get_data(as_text=True)
            self.assertIn("The server is not set up yet. Next step: Players.", page)
            self.assertIn('href="/opendmtq/admin/setup">Continue the setup</a>', page)
            # The setup opens at the step that is left.
            self.assertIn("Accounts for the players", inst.client.get("/opendmtq/admin/setup").get_data(as_text=True))
            self.make(inst, name="Sena", password="hunter22")
            self.assertNotIn("The server is not set up yet", inst.client.get("/opendmtq/admin/").get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class FormChecksTest(unittest.TestCase):
    """A form's own checks are the page's (admin.js), in its look and its language: the browser's bubble would show in the
    browser's language, outside the design. The server checks the same again."""

    # A field the browser would check: one it must have, a pattern, a least value or length, a date (with a time) or a number.
    RULE = re.compile(r'\brequired\b|\bpattern="|\bmin="|\bminlength="|type="(?:date|datetime-local|number)"')

    def test_every_field_with_a_rule_is_checked_by_the_page_in_its_words(self):
        templates = os.path.join(os.path.dirname(admin.__file__), "templates")
        texts = {}
        for name in sorted(os.listdir(templates)):
            with open(os.path.join(templates, name), encoding="utf-8") as f:
                texts[name] = f.read()
        fields_in = lambda markup: [f for f in re.findall(r"<(?:input|select|textarea)\b[^>]*>", markup)
                                    if 'type="hidden"' not in f and self.RULE.search(f)]
        # The steps a form takes from a macro of their own (settings_macros.html's database move: the Settings card's and
        # the first setup's other database's): their fields count in each form that calls it.
        steps = {m.group(1): fields_in(m.group(2)) for text in texts.values()
                 for m in re.finditer(r"{% macro (\w+)\(.*?%}(.*?){% endmacro %}", text, re.S) if "<form" not in m.group(2)}
        steps = {name: fields for name, fields in steps.items() if fields}
        self.assertIn("move_steps", steps)
        checked = 0
        for name, text in texts.items():
            for form in re.finditer(r"<form\b([^>]*)>(.*?)</form>", text, re.S):
                called = [f for macro, fields in steps.items() if re.search(r"\b%s\(" % macro, form.group(2)) for f in fields]
                for field in fields_in(form.group(2)) + called:
                    checked += 1
                    # The form leaves the check to the page, and the field has the words for it, as plain text.
                    self.assertIn("novalidate", form.group(1), f"{name}: {field}")
                    self.assertRegex(field, r"""data-bad="\{\{ tp\('[\w.]+'\) \}\}\"""", f"{name}: {field}")
        # The sign-in's two, the account's ID and passwords, a token's name, the setup's ID, the other address, the two
        # files, the recordings' limits, the plays' days, the Server page's new port and the app's new name, the owner's new
        # password twice, the site's notice with its end, and a new webhook's address; a player's currency, level,
        # experience and ban reason, and what a new player starts with; the Settings card's time limits, its database's and
        # cache's ports, the cache's database number, the move's kind and its tick that replaces another server's data there;
        # the setup's other database's kind, port and that tick (the move's steps, as the card has them); a sign-in service's
        # steps where one is added, where one is finished and where one is changed (which one, its address, its client or its service account with
        # the directory's address and port and its wrong passwords, the groups or the domain, its name), and the person an
        # account is linked to in a directory; the line of a mail and when it goes out, the days of a quest, the day a lock opens and
        # its two times: none of them left out.
        self.assertEqual(checked, 77)

    def test_the_sign_in_and_the_password_fields_are_labelled_with_show_and_the_kept_id(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            login = inst.client.get("/opendmtq/admin/login").get_data(as_text=True)
            # Each field named by a label of its own, the password field's Show pointing at it, the ID kept for next time.
            self.assertIn('<label for="login-name">', login)
            self.assertIn('id="login-name"', login)
            self.assertIn('<label for="login-password">', login)
            self.assertIn('aria-controls="login-password"', login)
            self.assertIn('data-remember="admin"', login)
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            # Both password fields of Make an account have Show; the second says when it is not the first.
            self.assertIn('aria-controls="acc-password"', page)
            self.assertIn('aria-controls="acc-password2"', page)
            self.assertIn('data-same="password" data-same-bad="The two passwords are not the same."', page)

    def test_the_words_are_in_the_pages_language(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            inst.client.set_cookie("opendmtq_lang", "ko")
            login = inst.client.get("/opendmtq/admin/login").get_data(as_text=True)
            # Each field's own words when left empty, said under it; Show and Hide in the password field.
            self.assertIn('data-bad="아이디를 입력하세요."', login)
            self.assertIn('data-bad="비밀번호를 입력하세요."', login)
            self.assertIn('data-show="보기" data-hide="숨기기"', login)
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/accounts").get_data(as_text=True)
            self.assertIn('data-bad="아이디는 영문, 숫자, 마침표(.), 하이픈(-), 밑줄(_)로 3~20자입니다."', page)
            self.assertIn('data-bad="토큰 이름은 1~40자입니다."', page)

    def test_the_server_still_refuses_what_the_page_would_not_send(self):
        # A browser without the page's script, or a request of another program: the server's own words, as before.
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            inst.sign_in()
            page = inst.client.post("/opendmtq/admin/accounts", data={"csrf": page_token(inst), "action": "create", "name": "x"},
                                    follow_redirects=True).get_data(as_text=True)
            self.assertIn("An ID is 3 to 20 Latin letters, digits, dots, dashes or underscores.", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LogWordsTest(unittest.TestCase):
    """WIN-491: where an error's details are, as the install has them: Docker's ./opendmtq logs admin in a container; on a
    host install and the Windows zip, which have no logs command (OpenDMTQ.exe logs answered "invalid choice"), the file
    the admin pages' own output goes to, by its path, in both languages."""

    def words(self, lang):
        """err.see_log, err.text and job.failed in a request of the language lang."""
        headers = {"Cookie": "opendmtq_lang=ko"} if lang == "ko" else {}
        with admin.core.app.test_request_context("/opendmtq/admin/", headers=headers):
            return [str(admin.core.t(key)) for key in ("err.see_log", "err.text", "job.failed")] + [admin.core.tp("err.see_log")]

    def test_the_log_is_named_as_the_install_has_it(self):
        with Install():
            for words in self.words("en") + self.words("ko"):
                self.assertIn("./opendmtq logs admin", words)
            logs = "C:\\Users\\x\\Open DMTQ\\data\\state\\logs"
            with mock.patch.dict(os.environ, {"OPENDMTQ_HOST_INSTALL": "yes"}), mock.patch.object(admin.core, "LOGS", logs):
                english, korean = self.words("en"), self.words("ko")
            for words in english + korean:
                self.assertIn(logs + "\\programs.log" if os.sep == "\\" else os.path.join(logs, "programs.log"), words)
                self.assertNotIn("./opendmtq", words)
            self.assertTrue(english[0].startswith("the server's log has the details: "), english[0])
            self.assertTrue(korean[2].startswith("처리하지 못했습니다. 자세한 내용은 서버 로그에 있습니다: "), korean[2])


class PageJobsTest(unittest.TestCase):
    """A backup, a restore and a change to the songs run as jobs from their pages, as a restore through the API does: what
    is quick answers as it always did, and a longer one is followed on its page and says the same when it ends."""

    def test_a_quick_backup_answers_as_before_and_is_noted_by_who_sent_it(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            r = inst.client.post("/opendmtq/admin/backups", data={"csrf": page_token(inst), "action": "create"})
            self.assertEqual(r.headers["Location"], "/opendmtq/admin/backups")
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            # Named by its day, as the list and its questions name it (ADM-568; before: its whole file name).
            self.assertRegex(page, r'class="flash ok" role="status" data-said>The backup of \d{4}-\d\d-\d\d \d\d:\d\d is made\.')
            job = admin.jobs.listing()[0]
            self.assertEqual((job["kind"], job["state"]), ("backup", "done"))
            # The API's view of it holds nothing of the page's own (its words with their markup, its signal).
            self.assertEqual(json.loads(json.dumps(admin.jobs.view(job)))["log"], [job["log"][0]])
            self.assertRegex(job["log"][0], r"^The backup of \d{4}-\d\d-\d\d \d\d:\d\d is made\.$")
            # Noted by the admin who pressed it, though the job noted it after the request.
            notes = admin_db.changes(inst.db)[::-1]
            self.assertEqual((notes[0]["what"], notes[0]["who"]), ("backups_page:create", "admin"))

    def test_a_long_one_is_followed_on_its_page_and_says_its_words_once_in_its_language(self):
        release = threading.Event()

        def slow(song_id, hide):
            # A song list that takes a while to make again.
            release.wait(10)
            return "Paper Planes"

        with Install() as inst, mock.patch.object(admin.jobs, "PAGE_WAIT", 0), mock.patch.object(admin.song_pages, "set_hidden", slow):
            csrf = page_token(inst)
            inst.client.set_cookie("opendmtq_lang", "ko")
            r = inst.client.post("/opendmtq/admin/songs", data={"csrf": csrf, "action": "hide", "song_id": "1"})
            job = re.fullmatch(r"/opendmtq/admin/songs\?job=(\w+)", r.headers["Location"]).group(1)
            # Its log on the page, which goes back to the page with the job's words once it ends, done or failed.
            page = inst.client.get(r.headers["Location"]).get_data(as_text=True)
            self.assertIn(f'data-job="/opendmtq/admin/jobs/{job}" data-done="/opendmtq/admin/songs?job={job}" '
                          f'data-failed="/opendmtq/admin/songs?job={job}" data-gone="/opendmtq/admin/songs"', page)
            self.assertIn("곡 목록을 바꾸는 중…", page)
            release.set()
            self.assertTrue(admin.jobs._jobs[job]["ended"].wait(10))
            r = inst.client.get(f"/opendmtq/admin/songs?job={job}")
            self.assertEqual(r.headers["Location"], "/opendmtq/admin/songs")
            # In the page's language, though the job ran after its request.
            self.assertIn("Paper Planes 곡을 숨겼습니다.", inst.client.get("/opendmtq/admin/songs").get_data(as_text=True))
            # Said once: the same address again says nothing more.
            inst.client.get(f"/opendmtq/admin/songs?job={job}")
            self.assertNotIn("곡을 숨겼습니다", inst.client.get("/opendmtq/admin/songs").get_data(as_text=True))
            # A job this service does not know (it started again): the page without it.
            self.assertEqual(inst.client.get("/opendmtq/admin/songs?job=gone").headers["Location"], "/opendmtq/admin/songs")

    def test_a_restore_on_its_page_is_the_apis_job(self):
        with Install() as inst:
            old_game_database(admin.core.DB, [])
            csrf = page_token(inst)
            name = admin.backups.make_backup("manual")
            r = inst.client.post(f"/opendmtq/admin/backups/{name}", data={"csrf": csrf, "action": "restore"})
            self.assertEqual(r.headers["Location"], "/opendmtq/admin/backups")
            page = inst.client.get("/opendmtq/admin/backups").get_data(as_text=True)
            self.assertRegex(page, r"Restored the backup of \d{4}-\d\d-\d\d \d\d:\d\d\. The state before it is kept as the "
                                   r"newest backup\.")
            self.assertNotIn(f"<code>{name}</code>", page)
            job = admin.jobs.listing()[0]
            self.assertEqual((job["kind"], job["state"], job["backup"]), ("restore", "done", name))
            self.assertFalse(admin.backups._restoring.locked())
            notes = admin_db.changes(inst.db)[::-1]
            self.assertEqual((notes[0]["what"], notes[0]["target"], notes[0]["who"]), ("backup_action:restore", name, "admin"))

    def test_a_job_stopped_by_an_error_of_its_own_says_it_did_not_work(self):
        with Install() as inst:
            inst.sign_in()

            def broken(say):
                raise RuntimeError("a bug")

            # (The error goes to this service's log, kept out of the tests' output here.)
            with admin.app.test_request_context(), mock.patch.object(admin.app.logger, "exception") as logged:
                job = admin.jobs._jobs[admin.jobs.start_page_task("backup", broken)]
                self.assertTrue(job["ended"].wait(10))
            logged.assert_called_once()
            self.assertEqual(job["state"], "failed")
            with admin.app.test_request_context():
                admin.jobs.flash_said(job)
                import flask
                self.assertEqual(flask.get_flashed_messages(with_categories=True),
                                 [("bad", "That did not work. The server's log has the details: ./opendmtq logs admin")])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PageScriptTest(unittest.TestCase):
    """What the pages do in the browser is admin.js, one file the browser keeps: no page sends it again inside itself."""

    def test_the_pages_carry_no_script_of_their_own(self):
        templates = os.path.join(os.path.dirname(admin.__file__), "templates")
        inline = []
        for name in sorted(os.listdir(templates)):
            with open(os.path.join(templates, name), encoding="utf-8") as f:
                text = f.read()
            # A script in the page, or a handler in an attribute (oninput="..."), anywhere.
            inline += [(name, body.strip()[:60]) for body in re.findall(r"<script\b[^>]*>(.*?)</script>", text, re.S) if body.strip()]
            inline += [(name, handler) for handler in re.findall(r"\son[a-z]+=\"", text)]
        # Only the line that marks a page as arriving, which must be on before the page is first drawn.
        # And the page between a sign-in service and this server, none of the admin pages': it sends its form on, or shows its
        # other language.
        self.assertEqual(inline, [("base.html", 'document.documentElement.classList.add("arriving");setTimeou'),
                                  ("signin_land.html", '(function (f) { if (f.key) f.key.value = location.hash.slice'),
                                  ("signin_land.html", '// The other language: shown at once, and kept for the next ')])
