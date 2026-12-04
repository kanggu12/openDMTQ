"""The Server page and what it does (admin/lifecycle.py): its state on each install, restart and uninstall asked of the
server's program, the repair (repair.py), the data part by part and deleting it (server_data.py), the list of the
program's files (manifest.py), and the same through the API.

Flask is installed in the tools image only; outside it the page's tests are skipped (CI runs them there). The data, the
repair's steps and the list need only the standard library."""

import contextlib
import hashlib
import html
import importlib.util
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest

from tests import admin_db
from tests.test_data_common import FreshDatabases
from tests.test_data_move import put_provider
from unittest import mock

from opendmtq_tools import manifest, owner, repair, server_data
from opendmtq_tools.data import schema as db_schema

HAVE_FLASK = importlib.util.find_spec("flask") is not None
if HAVE_FLASK:
    from opendmtq_tools import admin
    from tests.test_admin import Install


def write(path, data=b"x"):
    """A file with its folders."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def layout_in(root):
    """The data's layout under root, as a host install has it."""
    return server_data.Layout({"OPENDMTQ_DB": os.path.join(root, "state", "dmtq.db3"), "OPENDMTQ_APK": os.path.join(root, "apk"),
                               "OPENDMTQ_BACKUPS": os.path.join(root, "backups"), "OPENDMTQ_CUSTOM": os.path.join(root, "custom"),
                               "OPENDMTQ_LOGS": os.path.join(root, "state", "logs"),
                               "OPENDMTQ_CONTENT": os.path.join(root, "content")})


def server_with_data(root):
    """A server's data with something in every part: players and plays, an account and a token, a closed recording and one
    still being made, an added song, an app, two backups, logs, the game's files and the signing key."""
    os.makedirs(os.path.join(root, "state"), exist_ok=True)
    # The database as the server's start makes it (every table of the schema; an install of the tests' own has made it
    # already), with rows in it.
    path = os.path.join(root, "state", "dmtq.db3")
    con = sqlite3.connect(path if os.path.exists(path) else admin_db.make(path))
    con.executescript("""INSERT INTO Member (id, nickname) VALUES (1, 'one'), (2, 'two');
        INSERT INTO Play (user_id, score) VALUES (1, 900000), (2, 800000);
        INSERT INTO SiteUser (name, pass, created_at) VALUES ('player1', 'x', 0);
        INSERT INTO ApiToken (id, name, scope, hash, admin, created_at) VALUES ('000000000001', 'nightly', 'write', 'h', 'admin', 1);
        UPDATE BoardStamp SET n = 7;
        INSERT INTO LiveSetting (name, value) VALUES ('rec_cap_gb', '20'), ('on', '1');
        INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', '{"text": "Up.", "until": null, "at": 1, "by": "admin"}', 1);
        INSERT INTO AuditLog (at, what, target, named, who) VALUES (1, 'login:ok', '', 1, 'admin');""")
    con.commit()
    con.close()
    write(os.path.join(root, "state", "live-rec", "1", "1800000000", "0.ts"), b"r" * 1000)
    write(os.path.join(root, "state", "live-rec", "2", "1800000100", ".open"), b"")
    write(os.path.join(root, "state", "live-rec", "limits.json"), b'{"cap_gb": 20}')
    write(os.path.join(root, "custom", "songs", "301", "song.json"), json.dumps({"name": "added"}).encode())
    write(os.path.join(root, "custom", "thumbs", "added.jpg"))
    write(os.path.join(root, "custom", "ids.json"), b"{}")
    write(os.path.join(root, "apk", "out", "OpenDMTQ-x.apk"), b"a" * 5000)
    write(os.path.join(root, "apk", "out", "latest.json"), b"{}")
    write(os.path.join(root, "apk", "keystore", "key.jks"), b"k")
    write(os.path.join(root, "backups", "opendmtq-20260101-000000-manual.tar.gz"), b"b" * 300)
    write(os.path.join(root, "backups", "opendmtq-20260102-000000-daily.tar.gz"), b"b" * 300)
    write(os.path.join(root, "state", "logs", "access.log"), b"GET /\n" * 50)
    write(os.path.join(root, "state", "logs", "access.log.1"), b"GET /\n" * 50)
    write(os.path.join(root, "state", "changes.log"), b'{"what": "login:ok"}\n')
    write(os.path.join(root, "content", "web", "patch", "file.csv"), b"g" * 2000)
    write(os.path.join(root, "apk", "base", "client.apk"), b"c" * 3000)



def kept_state(name, value):
    """A value the server keeps in its database (ServerState), written as the pages read it back (shared.put_value): the
    moves the server's start notes there."""
    from opendmtq_tools import shared
    with admin.core.db() as con:
        shared.put_value(con, name, value)

def season(con):
    """What the owner of a server set up for its game, and what one player did with it, in con (any of the databases')."""
    later = int(time.time()) + 86400
    for text, rows in (
        ("INSERT INTO PlayLock (kind, target, rules, from_at, until_at, changed_at, changed_by) VALUES (?, ?, ?, ?, ?, 1, 'admin')",
         [("song", 12, '[{"type": "level", "value": 5}]', None, None), ("item", 100001, "[]", 1, later)]),
        ("INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by) VALUES (?, ?, 1, 'admin')", [(120, 500)]),
        ("INSERT INTO GameSetting (name, value) VALUES (?, ?)", [("start_mpoint", "700"), ("quest_rule_weekly", '{"each": "week"}')]),
        ("INSERT INTO Quest (place, pos, set_key, is_on, words, goals, gifts, players, made_at, changed_at) VALUES (?, ?, ?, ?, '{}', '[]', '[]', '[]', 1, 1)",
         [("weekly", 1, "weekly", 1), ("game", 1, "", 0)]),
        ("INSERT INTO Mail (set_key, words, gift, who, since_guid, players, show_at, until_at, made_at, made_by, withdrawn_at) "
         "VALUES (?, ?, '', ?, ?, '[]', ?, ?, 1, 'admin', ?)",
         [("welcome", "stays: the ready-made one", "new", 0, 1, None, None), ("", "stays: for new players, with days left", "new", 2, 1, later, None),
          ("", "over", "new", 0, 1, 5, None), ("", "taken back", "new", 0, 1, None, 7), ("", "to everybody", "all", 0, 1, None, None),
          ("", "to some", "some", 0, 1, later, None), ("", "stays: to everybody, to come", "all", 0, later, None, None),
          ("", "stays: to new players, to come", "new", 2, later, later + 9, None), ("", "to some, to come", "some", 0, later, None, None),
          ("", "not sent", "all", 0, later, None, 7)]),
        ("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES (?, 'discord', 'en', '[]', 1)", [("https://chat.example/hook",)]),
        ("INSERT INTO WebhookTop (pattern_id, user_id, score, judgement) VALUES (?, 7, 1, 1)", [(120,)]),
        ("INSERT INTO PlayerState (guid, mpoint, qpoint, exp, changed_at) VALUES (?, 5, 5, 5, 1)", [(7,)]),
        ("INSERT INTO PlayerOpen (guid, kind, target, state, how, at) VALUES (?, 'song', 12, 'open', 'quest', 1)", [(7,)]),
        ("INSERT INTO PlayerQuest (guid, quest_id, round, counts, changed_at) VALUES (?, 1, 20261204, '[1]', 1)", [(7,)]),
        ("INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (?, 1, 1, 'game')", [(7,)]),
        ("INSERT INTO PlayerBan (guid, reason, since) VALUES (?, '', 1)", [(7,)]),
        # The highest player there is, on a server that has not counted yet: the mail above is for those who come after.
        ("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, 'seven', '7', 'acc-7', 'phone-7')", [(7,)]),
    ):
        con.executemany(text, rows)


def check_season(test, rows):
    """season()'s server after its players were deleted. rows: a SELECT's rows as tuples."""
    test.assertEqual(rows("SELECT kind, target FROM PlayLock ORDER BY kind"), [("item", 100001), ("song", 12)])
    test.assertEqual(rows("SELECT pattern_id, point FROM ChartPrice"), [(120, 500)])
    test.assertEqual(rows("SELECT name, value FROM GameSetting ORDER BY name"), [("quest_rule_weekly", '{"each": "week"}'), ("start_mpoint", "700")])
    test.assertEqual(rows("SELECT place, set_key, is_on FROM Quest ORDER BY id"), [("weekly", "weekly", 1), ("game", "", 0)])
    test.assertEqual(rows("SELECT words FROM Mail ORDER BY id"), [("stays: the ready-made one",), ("stays: for new players, with days left",),
                                                                              ("stays: to everybody, to come",), ("stays: to new players, to come",)])
    test.assertEqual(rows("SELECT url FROM Webhook"), [("https://chat.example/hook",)])
    for table in ("Member", "Play", "PlayerState", "PlayerOpen", "PlayerQuest", "PlayerMail", "PlayerBan", "WebhookTop"):
        test.assertEqual(rows(f"SELECT COUNT(*) FROM {table}"), [(0,)], table)
    # Whoever comes next has a number after everybody's who was here, and is new to a mail for new players.
    test.assertEqual(rows("SELECT last FROM MemberNumber"), [(7,)])


class SeasonTest(FreshDatabases):
    """The players, their records and the accounts deleted, on SQLite and on the network database a run names (ADM-660)."""

    def test_what_the_owner_set_up_stays(self):
        # The part's name says players, scores and accounts, and that is what goes: the locks, the quests with each line's rule, the
        # prices, the start values, the chats and the mails that wait for new players stay (before, all of them went).
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                d.write("test", season)
                where = {"OPENDMTQ_DB": d.settings.path} if d.dialect == "sqlite" else {
                    "DATABASE_URL": d.settings.url, "DATABASE_PASSWORD": d.settings.password or ""}
                said = []
                self.assertEqual(server_data.delete(server_data.Layout(where), ["database"], say=said.append), {"database": True}, said)
                check_season(self, lambda text, d=d: [tuple(r) for r in d.rows(text)])


class DataTest(unittest.TestCase):
    """server_data.py: each part's size, and each part deleted as the Server page and the command lines delete it, while a
    server may run (ADM-110)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        server_with_data(self.root)
        self.layout = layout_in(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def test_every_part_is_counted(self):
        sizes = server_data.sizes(self.layout)
        self.assertEqual(list(sizes), list(server_data.PARTS))
        self.assertEqual(sizes["recordings"]["bytes"], 1000 + len(b'{"cap_gb": 20}'))
        self.assertEqual(sizes["apps"]["bytes"], 5002)
        self.assertEqual(sizes["backups"]["bytes"], 600)
        self.assertEqual(sizes["game"]["bytes"], 5000)
        self.assertTrue(all(info["can_delete"] for info in sizes.values()))

    def test_a_file_linked_twice_counts_once(self):
        # A broadcast's piece is in its stream and in its recording.
        os.link(self.path("state", "live-rec", "1", "1800000000", "0.ts"), self.path("state", "live-rec", "1", "1800000000", "1.ts"))
        self.assertEqual(server_data.sizes(self.layout)["recordings"]["bytes"], 1000 + len(b'{"cap_gb": 20}'))

    def test_the_database_loses_its_rows_and_keeps_its_tables_and_tokens(self):
        done = server_data.delete(self.layout, ["database"], say=lambda line: None)
        self.assertEqual(done, {"database": True})
        con = sqlite3.connect(self.path("state", "dmtq.db3"))
        try:
            counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in ("Member", "Play", "SiteUser", "ApiToken", "BoardStamp")}
        finally:
            con.close()
        self.assertEqual(counts, {"Member": 0, "Play": 0, "SiteUser": 0, "ApiToken": 1, "BoardStamp": 1})
        # What lived in files beside the database before 0.12.0 stays as it did (ADM-402): the notice, the record of
        # changes, the recordings' limits; and the broadcasts' own settings with them, as the rest the owner set.
        self.assertEqual(admin_db.state(self.layout.db, "notice")["text"], "Up.")
        self.assertEqual(len(admin_db.changes(self.layout.db)), 1)
        self.assertEqual(admin_db.rows(self.layout.db, "SELECT name, value FROM LiveSetting ORDER BY name"), [("on", "1"), ("rec_cap_gb", "20")])

    def test_every_table_is_one_that_goes_or_stays(self):
        # A table that is new is put among what stays or what goes by whoever adds it.
        go = {"Member", "Play", "PlayLog", "AchievementDate", "LiveSwitch", "PlayerState", "PlayerItem", "PlayerUnlock", "PlayerPurchase",
              "PlayerBan", "PlayerOpen", "PlayerQuest", "PlayerMail", "SignIn", "PlayerDevice", "SiteUser", "IdentityLink", "SignInEvent",
              "WebhookMessage", "WebhookState", "WebhookTop"}
        # Their mails for new players stay, with the pictures in them.
        partly = {"Mail", "MailPicture"}
        there = {t.name for t in db_schema.Schema.load().tables}
        self.assertEqual(there - go - partly, set(server_data.KEPT_TABLES))
        self.assertEqual(go - there, set())

    def test_the_sign_in_providers_stay_and_whose_account_was_whose_goes(self):
        # DB-189: the providers are the server's setup, as the API's tokens are; who each deleted account was at a provider
        # and the record of their sign-ins go with the accounts.
        con = sqlite3.connect(self.path("state", "dmtq.db3"))
        try:
            con.execute("INSERT INTO IdentityProvider (id, kind, name, position, doors, settings, secrets, rules, made_at, changed_at) "
                        "VALUES ('idp1', 'oidc', 'Our sign-in', 0, '[\"admin\", \"site\"]', '{}', '{}', '{}', 1, 1)")
            con.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES ('idp1', 's1', 'player1', 'p', 1)")
            con.execute("INSERT INTO SignInEvent (at, provider, door, outcome) VALUES (1, 'idp1', 'site', 'ok')")
            con.commit()
        finally:
            con.close()
        server_data.delete(self.layout, ["database"], say=lambda line: None)
        self.assertEqual(admin_db.rows(self.layout.db, "SELECT id, name FROM IdentityProvider"), [("idp1", "Our sign-in")])
        for table in ("SiteUser", "IdentityLink", "SignInEvent"):
            self.assertEqual(admin_db.rows(self.layout.db, f"SELECT COUNT(*) FROM {table}"), [(0,)], table)

    def test_the_highest_player_number_stays_so_no_deleted_number_is_handed_out_again(self):
        # ADM-412: the number a new phone takes comes after the highest ever handed out (MemberNumber); a deletion of the
        # database keeps it, or the next phone would take a deleted player's number and their kept recordings.
        con = sqlite3.connect(self.path("state", "dmtq.db3"))
        try:
            con.execute("DELETE FROM MemberNumber")
            con.execute("INSERT INTO MemberNumber (last) VALUES (2)")
            con.commit()
        finally:
            con.close()
        server_data.delete(self.layout, ["database"], say=lambda line: None)
        con = sqlite3.connect(self.path("state", "dmtq.db3"))
        try:
            kept = con.execute("SELECT last FROM MemberNumber").fetchall()
        finally:
            con.close()
        self.assertEqual(kept, [(2,)])

    def test_a_recording_being_made_stays_and_so_do_the_limits(self):
        server_data.delete(self.layout, ["recordings"], say=lambda line: None)
        self.assertFalse(os.path.exists(self.path("state", "live-rec", "1")))
        self.assertTrue(os.path.exists(self.path("state", "live-rec", "2", "1800000100", ".open")))
        self.assertTrue(os.path.exists(self.path("state", "live-rec", "limits.json")))

    def test_added_songs_go_with_their_tiles_and_their_ids_stay(self):
        server_data.delete(self.layout, ["songs"], say=lambda line: None, rebuild=False)
        self.assertFalse(os.path.exists(self.path("custom", "songs")))
        self.assertFalse(os.path.exists(self.path("custom", "thumbs", "added.jpg")))
        self.assertTrue(os.path.exists(self.path("custom", "ids.json")))

    def test_apps_go_and_the_signing_key_stays(self):
        server_data.delete(self.layout, ["apps"], say=lambda line: None)
        self.assertEqual(os.listdir(self.path("apk", "out")), [])
        self.assertTrue(os.path.exists(self.path("apk", "keystore", "key.jks")))

    def test_backups_go_but_the_one_kept(self):
        server_data.delete(self.layout, ["backups"], keep=["opendmtq-20260102-000000-daily.tar.gz"], say=lambda line: None)
        self.assertEqual(os.listdir(self.path("backups")), ["opendmtq-20260102-000000-daily.tar.gz"])

    def test_logs_are_emptied_in_place_and_their_old_copies_go(self):
        server_data.delete(self.layout, ["logs"], say=lambda line: None)
        self.assertEqual(os.path.getsize(self.path("state", "logs", "access.log")), 0)
        self.assertFalse(os.path.exists(self.path("state", "logs", "access.log.1")))
        self.assertEqual(os.path.getsize(self.path("state", "changes.log")), 0)
        # The record of changes in the database, emptied with the logs (ADM-402).
        self.assertEqual(admin_db.changes(self.layout.db), [])

    def test_the_game_files_go_and_their_folders_stay(self):
        server_data.delete(self.layout, ["game"], say=lambda line: None)
        self.assertEqual(os.listdir(self.path("content")), [])
        self.assertEqual(os.listdir(self.path("apk", "base")), [])

    def test_a_part_it_cannot_write_is_left_as_it_is(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes anywhere")
        os.chmod(self.path("content"), 0o555)
        try:
            self.assertFalse(server_data.sizes(self.layout)["game"]["can_delete"])
            self.assertEqual(server_data.delete(self.layout, ["game"], say=lambda line: None), {"game": False})
            self.assertTrue(os.path.exists(self.path("content", "web")))
        finally:
            os.chmod(self.path("content"), 0o755)

    def test_no_such_part(self):
        with self.assertRaises(ValueError):
            server_data.delete(self.layout, ["everything"])

    def test_the_backup_holds_the_database_the_key_and_the_added_songs(self):
        name = server_data.backup(self.layout)
        with tarfile.open(self.path("backups", name)) as tar:
            names = tar.getnames()
        self.assertIn("dmtq.db3", names)
        self.assertIn("keystore/key.jks", names)
        self.assertIn("custom/songs/301/song.json", names)
        if os.name == "posix":
            self.assertEqual(os.stat(self.path("backups", name)).st_mode & 0o077, 0)

    def test_the_command_backs_up_first_and_keeps_that_backup(self):
        with mock.patch.dict(os.environ, {"OPENDMTQ_DB": self.layout.db, "OPENDMTQ_APK": self.layout.apk,
                                          "OPENDMTQ_BACKUPS": self.layout.backups, "OPENDMTQ_CUSTOM": self.layout.custom,
                                          "OPENDMTQ_LOGS": self.layout.logs, "OPENDMTQ_CONTENT": self.layout.content}):
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(server_data.main(["delete", "backups", "--backup"]), 0)
        made = [line.split(" ", 1)[1] for line in out.getvalue().splitlines() if line.startswith("backup ")]
        self.assertEqual(os.listdir(self.path("backups")), made)


class BeforeUpdateTest(unittest.TestCase):
    """The owner's one file, kept as a backup before a new release changes its tables (server_data before-update)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        os.makedirs(os.path.join(self.root, "state"))
        os.makedirs(os.path.join(self.root, "backups"))
        self.db = os.path.join(self.root, "state", "dmtq.db3")
        self.environ = {"OPENDMTQ_DB": self.db, **{f"OPENDMTQ_{n.upper()}": os.path.join(self.root, n) for n in ("backups", "apk", "custom", "logs", "content")}}

    def command(self):
        """The command a start runs: (its status, the backup it names, what it says of a failure)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("DATABASE_URL", None)
            return server_data.main(["before-update"]), out.getvalue().strip(), err.getvalue().strip()

    def at(self, version, name):
        """A server's file at that version of the schema, None for one from before there were versions; with a player."""
        if os.path.exists(self.db):
            os.remove(self.db)
        admin_db.make(self.db)
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO Member (guid, udid, nickname) VALUES (7, 'a', 'Sena')")
        con.execute("DELETE FROM OdqSchema")
        if version is None:
            con.execute("DROP TABLE OdqSchema")
        else:
            con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, ?, 1, 'x')", (version, name))
        con.commit()
        con.close()

    def test_an_older_releases_file_is_kept_by_its_release(self):
        # Before: the update changed the file in place, and the release before does not start on it.
        now = server_data.db_schema.Schema.load().version
        for version, name, reason in ((now - 1, "0.12.0: the whole schema", "update-from-0.12.0"), (None, "", "update")):
            self.at(version, name)
            status, kept, _ = self.command()
            self.assertEqual(status, 0)
            self.assertRegex(kept, rf"^opendmtq-server-backup-\d{{8}}-\d{{6}}-{reason}\.tar\.gz$")
            with tarfile.open(os.path.join(self.root, "backups", kept)) as tar:
                tar.extract("dmtq.db3", self.root, filter="data")
            con = sqlite3.connect(os.path.join(self.root, "dmtq.db3"))
            self.assertEqual(con.execute("SELECT nickname FROM Member").fetchall(), [("Sena",)])
            if version:
                self.assertEqual(con.execute("SELECT MAX(version) FROM OdqSchema").fetchone()[0], version)
            con.close()
            # The start that failed is tried again: made already, until the file changes.
            self.assertEqual(self.command(), (0, "", ""))
            later = time.time() + 60
            os.utime(self.db, (later, later))
            self.assertNotEqual(self.command()[1], "")
        # Nothing but backups beside them.
        self.assertEqual([n for n in os.listdir(os.path.join(self.root, "backups")) if not n.endswith(".tar.gz")], [])

    def test_where_there_is_nothing_to_keep(self):
        now = server_data.db_schema.Schema.load().version
        # A new server, this release's own tables, a newer release's, an empty file and a damaged one (the start says what it is).
        self.assertEqual(self.command(), (0, "", ""))
        for version in (now, now + 1):
            self.at(version, "x: y")
            self.assertEqual(self.command(), (0, "", ""), version)
        for data in (b"", b"no database at all" * 400):
            write(self.db, data)
            self.assertEqual(self.command(), (0, "", ""))
        self.assertEqual(os.listdir(os.path.join(self.root, "backups")), [])

    def test_one_that_cannot_be_kept_says_why(self):
        self.at(server_data.db_schema.Schema.load().version - 1, "0.12.0: x")
        with mock.patch.object(server_data.tarfile, "open", side_effect=OSError(28, "No space left on device")):
            status, kept, why = self.command()
        self.assertEqual((status, kept), (1, ""))
        self.assertEqual(why, "no backup was made: the disk is full")
        self.assertEqual(os.listdir(os.path.join(self.root, "backups")), [])

    @unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
    def test_the_backups_page_calls_it_before_an_update(self):
        self.assertEqual(admin.backups.backup_kind("opendmtq-server-backup-20261203-120000-update-from-0.12.0.tar.gz"), "bak.kind_deploy")


class ManifestTest(unittest.TestCase):
    """manifest.py: the list of the program's files, what differs from it, and each one put back from the release's own
    code (SRV-45)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self._tmp.name, "OpenDMTQ")
        write(os.path.join(self.root, "opendmtq"), b"#!/usr/bin/env python3\n")
        write(os.path.join(self.root, "host", "opendmtq_host", "cli.py"), b"print('cli')\n")
        write(os.path.join(self.root, "server", "portal", "login.php"), b"<?php\n")
        # What is no program file: the settings, the data, this install's own folder, Python's caches.
        write(os.path.join(self.root, ".env"), b"ADMIN_PASSWORD=x\n")
        write(os.path.join(self.root, "data", "state", "dmtq.db3"), b"db")
        write(os.path.join(self.root, "host", "opendmtq_host", "__pycache__", "cli.cpython-312.pyc"), b"pyc")

    def tearDown(self):
        self._tmp.cleanup()

    def release(self):
        """The release's code as GitHub's archive has it: one folder on top."""
        archive = os.path.join(self._tmp.name, "release.tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            for rel in ("opendmtq", "host/opendmtq_host/cli.py", "server/portal/login.php"):
                tar.add(os.path.join(self.root, *rel.split("/")), arcname=f"openDMTQ-0.11.0/{rel}")
        return "file://" + archive

    def test_the_list_has_the_program_and_nothing_else(self):
        listed = os.path.join(self.root, ".host", "manifest.sha256")
        manifest.write(self.root, listed)
        entries = manifest.read(listed)
        self.assertEqual(sorted(entries), ["host/opendmtq_host/cli.py", "opendmtq", "server/portal/login.php"])
        self.assertEqual(entries["opendmtq"], hashlib.sha256(b"#!/usr/bin/env python3\n").hexdigest())
        self.assertEqual(manifest.find(self.root), listed)
        self.assertEqual(manifest.check(self.root, entries), ([], []))

    def test_sha256sum_lines_read_the_same(self):
        # What host/get.sh writes: sha256sum's "./path".
        listed = os.path.join(self._tmp.name, "list")
        with open(listed, "w", encoding="utf-8") as f:
            f.write(f"{hashlib.sha256(b'#!/usr/bin/env python3' + bytes([10])).hexdigest()}  ./opendmtq\n")
        self.assertEqual(list(manifest.read(listed)), ["opendmtq"])

    def test_what_is_missing_or_changed_is_found_and_put_back(self):
        url = self.release()
        listed = os.path.join(self.root, ".host", "manifest.sha256")
        manifest.write(self.root, listed)
        entries = manifest.read(listed)
        os.remove(os.path.join(self.root, "server", "portal", "login.php"))
        write(os.path.join(self.root, "host", "opendmtq_host", "cli.py"), b"broken")
        missing, changed = manifest.check(self.root, entries)
        self.assertEqual((missing, changed), (["server/portal/login.php"], ["host/opendmtq_host/cli.py"]))
        put = manifest.put_back(self.root, entries, missing + changed, url)
        self.assertEqual(sorted(put), ["host/opendmtq_host/cli.py", "server/portal/login.php"])
        self.assertEqual(manifest.check(self.root, entries), ([], []))

    def test_the_repair_puts_them_back_from_the_release_or_says_which(self):
        url = self.release()
        manifest.write(self.root, os.path.join(self.root, ".host", "manifest.sha256"))
        write(os.path.join(self.root, "host", "opendmtq_host", "cli.py"), b"broken")
        # No release to ask (no VERSION, no copy given): said by name.
        with mock.patch.dict(os.environ, {"OPENDMTQ_TARBALL": ""}):
            self.assertEqual(repair.files(self.root, ""), ("bad", "host/opendmtq_host/cli.py"))
        with mock.patch.dict(os.environ, {"OPENDMTQ_TARBALL": url}):
            self.assertEqual(repair.files(self.root, "0.11.0"), ("fixed", "host/opendmtq_host/cli.py"))
        self.assertEqual(repair.files(self.root, "0.11.0")[0], "ok")

    def test_an_install_without_a_list_is_skipped(self):
        self.assertEqual(repair.files(self.root, "0.11.0"), ("skip", ""))


class RepairStepsTest(unittest.TestCase):
    """repair.py's steps that need no admin pages: the folders, the database, the owner's sign-in, the app (SRV-46)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        server_with_data(self.root)
        self.layout = layout_in(self.root)
        # Its backups as the server makes them: one that puts nothing back is not named.
        for name in ("opendmtq-20260101-000000-manual.tar.gz", "opendmtq-20260102-000000-daily.tar.gz"):
            with tarfile.open(os.path.join(self.root, "backups", name), "w:gz") as tar:
                tar.add(self.layout.db, arcname="dmtq.db3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_missing_folders_are_made_again(self):
        import shutil
        shutil.rmtree(os.path.join(self.root, "backups"))
        state, detail = repair.folders(self.layout)
        self.assertEqual(state, "fixed")
        self.assertIn("backups", detail)
        self.assertTrue(os.path.isdir(os.path.join(self.root, "backups")))
        self.assertEqual(repair.folders(self.layout), ("ok", ""))

    def test_a_damaged_database_is_said(self):
        self.assertEqual(repair.database(self.layout), ("ok", ""))
        with open(self.layout.db, "r+b") as f:
            f.seek(100)
            f.write(b"\xff" * 4000)
        self.assertEqual(repair.database(self.layout)[0], "bad")

    def test_the_owner_sign_in_is_written_from_the_password(self):
        self.assertEqual(repair.owner_file(self.layout, "admin", "pw"), ("fixed", ""))
        self.assertEqual(repair.owner_file(self.layout, "admin", "pw"), ("ok", ""))
        # In the server's database (ServerKey owner), where the site reads it.
        kept = json.loads(admin_db.secret(self.layout.db, "owner"))
        name, stored = kept["name"], kept["pass"]
        self.assertEqual(name, "admin")
        self.assertTrue(owner.password_ok(stored, "pw"))
        self.assertEqual(repair.owner_file(self.layout, "admin", ""), ("skip", ""))

    def test_a_database_gone_beside_what_the_server_made_is_missing(self):
        # The file gone while the server's backups, its app and its key are beside it: "missing", with the newest backup
        # of its own (an uploaded one came from elsewhere); a new server with none of them: nothing to say yet (ADM-520;
        # before, "skip" in both cases, and the next start made a new, empty database without a word).
        os.remove(self.layout.db)
        write(os.path.join(self.root, "backups", "opendmtq-20260103-000000-uploaded.tar.gz"))
        self.assertEqual(repair.database(self.layout), ("missing", "opendmtq-20260102-000000-daily.tar.gz"))
        # No backup here, an app built: still missing, with no backup to name.
        for name in os.listdir(os.path.join(self.root, "backups")):
            os.remove(os.path.join(self.root, "backups", name))
        self.assertEqual(repair.database(self.layout), ("missing", ""))
        # Nothing the server makes beside its database once it has one: a new server's.
        os.remove(os.path.join(self.root, "apk", "out", "latest.json"))
        self.assertEqual(repair.database(self.layout), ("skip", ""))
        write(os.path.join(self.root, "apk", "keystore", "opendmtq.jks"), b"k")
        self.assertEqual(repair.database(self.layout), ("missing", ""))

    def test_another_servers_data_is_not_the_way_back(self):
        # A move that replaced another server's data kept it in a backup here (before-replace), newer than any of this
        # server's own: with the database gone, the way back is this server's own newest backup; with that backup alone,
        # none (it would bring back the other server's players), and it still says the server had a database (ADM-531;
        # before, the repair named the other server's data as holding this server's).
        os.remove(self.layout.db)
        other = "opendmtq-server-backup-20260105-000000-before-replace.tar.gz"
        write(os.path.join(self.root, "backups", other))
        self.assertEqual(repair.database(self.layout), ("missing", "opendmtq-20260102-000000-daily.tar.gz"))
        for name in os.listdir(os.path.join(self.root, "backups")):
            if name != other:
                os.remove(os.path.join(self.root, "backups", name))
        # Nothing else beside it that says the server had a database: that backup says so (a move is made from one).
        os.remove(os.path.join(self.root, "apk", "out", "latest.json"))
        self.assertEqual(repair.database(self.layout), ("missing", ""))
        status, lines = self.run_main(host_install=True)
        self.assertEqual(status, repair.DATABASE_MISSING)
        self.assertIn("  error the database is missing; no backup of this server's is here to restore it from", lines)
        self.assertNotIn(other, "\n".join(lines))

    def run_main(self, host_install):
        """repair.main() on this layout as a host install's or Docker Compose's command line runs it: (status, lines)."""
        out = io.StringIO()
        with mock.patch.object(repair.server_data, "Layout", return_value=self.layout), \
                mock.patch.object(repair, "install_root", return_value=""), \
                mock.patch.dict(os.environ, {"ADMIN_PASSWORD": "", "OPENDMTQ_HOST_INSTALL": "yes" if host_install else ""}), \
                contextlib.redirect_stdout(out):
            status = repair.main([])
        return status, out.getvalue().splitlines()

    def test_the_command_says_the_missing_database_and_ends_with_its_own_status(self):
        # Both command lines start no server on it (the status is theirs to read), and the line names the restore, by the
        # command's name on this system (SRV-330).
        os.remove(self.layout.db)
        for host_install, system, cli in ((True, "posix", "./opendmtq"), (False, "posix", "./opendmtq"), (True, "nt", "OpenDMTQ.exe")):
            with mock.patch.object(repair, "cli", lambda: cli) if system == "nt" else contextlib.nullcontext():
                status, lines = self.run_main(host_install=host_install)
            self.assertEqual(status, repair.DATABASE_MISSING)
            self.assertIn("  error the database is missing; the newest backup, opendmtq-20260102-000000-daily.tar.gz, holds "
                          f"the server's data: {cli} restore opendmtq-20260102-000000-daily.tar.gz puts it back", lines)
        # Nothing of the repair made an empty database in its place.
        self.assertFalse(os.path.exists(self.layout.db))

    def test_a_damaged_database_is_one_error_with_its_way_back(self):
        # DB-213: the backup that puts the data back, by name; no second error for what the owner's sign-in could not be written into, and nothing
        # written into the damaged file.
        from .spoil import spoil
        backup = "opendmtq-20260102-000000-daily.tar.gz"
        spoil(self.layout.db, "middle")
        with open(self.layout.db, "rb") as f:
            before = f.read()
        with mock.patch.object(repair, "owner_file", side_effect=AssertionError("written into a damaged file")):
            status, lines = self.run_main(host_install=True)
        self.assertEqual(status, 1)
        self.assertEqual([line for line in lines if line.startswith("  error ") and "database" in line],
                         ["  error the database is damaged (database disk image is malformed). The newest backup puts the data back: "
                          f"./opendmtq restore {backup}"])
        self.assertFalse(any(line.startswith("  error the owner's") for line in lines))
        with open(self.layout.db, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_each_step_is_said_in_words_with_the_command_lines_marks(self):
        # SRV-330: a line a step, its mark in the eighth column as the command lines' own lines have it, then words: no
        # "owner: skip" and no "result {...}" line of JSON (before, it printed both, raw, on the owner's terminal), nothing
        # for the program's files where the install keeps no list of them (a clone, a container).
        _, lines = self.run_main(host_install=True)
        self.assertIn("  ok    the database is whole", lines)
        self.assertIn("  note  the owner's sign-in for the players' site comes with the admin pages' start", lines)
        self.assertIn("  error no phone app for this address", lines)
        for line in lines:
            self.assertRegex(line, r"^  (ok    |note  |error )\S")
            self.assertNotIn("{", line)
            self.assertNotRegex(line, r"^\s*\w+: (ok|skip|fixed|bad|missing)\b")
        self.assertFalse(any("program's" in line or "program files" in line for line in lines))

    def test_a_start_notes_a_lost_database_beside_it_once(self):
        # SRV-331: the start's look (missing(): files only, no check of a whole database at every start) and its note
        # for the admin pages (database-lost.json beside the file: the time, the newest backup, the start going on with an
        # empty one), written once; a restore or a deletion takes it away (clear_lost). A file that is there is no lost
        # database (deleting the database on purpose empties its tables and keeps its file).
        self.assertIsNone(repair.missing(self.layout))
        os.remove(self.layout.db)
        self.assertEqual(repair.missing(self.layout), "opendmtq-20260102-000000-daily.tar.gz")
        folder = os.path.dirname(self.layout.db)
        path = repair.note_lost(self.layout, "opendmtq-20260102-000000-daily.tar.gz")
        self.assertEqual(path, os.path.join(folder, "database-lost.json"))
        note = repair.lost_note(folder)
        self.assertEqual((note["backup"], note["empty"]), ("opendmtq-20260102-000000-daily.tar.gz", True))
        self.assertLessEqual(abs(note["at"] - time.time()), 5)
        # The first note stays: a later start that finds the new file gone again says nothing new over it.
        repair.note_lost(self.layout, "other.tar.gz")
        self.assertEqual(repair.lost_note(folder)["backup"], "opendmtq-20260102-000000-daily.tar.gz")
        self.assertEqual([n for n in os.listdir(folder) if n.startswith(".database-lost-")], [])
        self.assertTrue(repair.clear_lost(folder))
        self.assertIsNone(repair.lost_note(folder))
        self.assertFalse(repair.clear_lost(folder))
        write(self.layout.db, b"any file at all")
        self.assertIsNone(repair.missing(self.layout))
        # An empty one is what a power cut leaves of one just made: SQLite takes it for a new database.
        write(self.layout.db, b"")
        self.assertEqual(repair.missing(self.layout), "opendmtq-20260102-000000-daily.tar.gz")

    def test_the_app_for_this_address_or_not(self):
        write(os.path.join(self.root, "apk", "out", "latest.json"), json.dumps({"file": "OpenDMTQ-x.apk", "host": "192.168.1.10"}).encode())
        self.assertEqual(repair.app(self.layout, "192.168.1.10"), ("ok", "OpenDMTQ-x.apk"))
        self.assertEqual(repair.app(self.layout, "192.168.1.20"), ("bad", "other_address"))
        os.remove(os.path.join(self.root, "apk", "out", "OpenDMTQ-x.apk"))
        self.assertEqual(repair.app(self.layout, "192.168.1.10"), ("bad", "missing"))
        os.remove(os.path.join(self.root, "apk", "base", "client.apk"))
        self.assertEqual(repair.app(self.layout, "192.168.1.10"), ("skip", ""))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class ServerPageTest(unittest.TestCase):
    """The Server page on each install, and what it asks of the server's program (ADM-108, ADM-109, ADM-111)."""

    def host(self, inst):
        """These pages as a host install has them: the run folder the server's program reads."""
        run = inst.path("run")
        os.makedirs(run, exist_ok=True)
        return mock.patch.multiple(admin.setup, HOST_INSTALL=True, RUN_DIR=run)

    def test_in_containers_it_says_the_commands(self):
        with Install() as inst:
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
        self.assertIn("./opendmtq down", page)
        self.assertIn("./opendmtq restart", page)
        self.assertIn("./opendmtq uninstall", page)
        self.assertNotIn('action="/opendmtq/admin/server/restart"', page)
        self.assertNotIn('action="/opendmtq/admin/server/uninstall"', page)
        # The one address, on the server's own port: never another.
        self.assertIn("http://192.168.0.10/opendmtq/admin/", page)

    def test_it_names_where_these_pages_open(self):
        # On a local network address at the address phones use; on the public port over HTTPS (--admin-public); else on
        # the server PC alone, said with what opens them from elsewhere where something does.
        cases = ((("192.168.0.10:8791", "yes", False, False), "http://192.168.0.10:8791/opendmtq/admin/", None),
                 (("game.example.com:8790", "yes", False, False), "https://game.example.com:8790/opendmtq/admin/", None),
                 (("game.example.com:8790", "no", False, False), "http://localhost:8790/opendmtq/admin/",
                  "--admin-public</code> puts them on the public port over HTTPS."),
                 (("game.example.com:8790", "yes", True, False), "http://localhost:8790/opendmtq/admin/",
                  "These pages open on the server PC alone, as localhost.</p>"),
                 (("game.example.com:8790", "no", False, True), "http://localhost:8000/opendmtq/admin/",
                  "to port 8000 of the api pod opens them."))
        for (host, public, host_install, kubernetes), address, words in cases:
            with Install() as inst, mock.patch.object(admin.core, "PUBLIC_HOST", host), \
                    mock.patch.dict(os.environ, {"ADMIN_ON_PUBLIC_PORT": public}), \
                    mock.patch.multiple(admin.setup, HOST_INSTALL=host_install, IN_KUBERNETES=kubernetes):
                inst.sign_in()
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn(f"<code>{address}</code>", page, host)
            if words:
                self.assertIn(words, page, host)
            else:
                self.assertNotIn('id="admin-local"', page, host)

    def test_what_the_pages_show_of_the_server_the_api_gives(self):
        # The data the pages show, not only their actions: the uninstall card's list on the Server page (as GET /server's
        # removes, item for item, on each install), and the site's download page's notice of a move to this address
        # (GET /server's moved, while the page says it: a month, to the address served now).
        with Install() as inst:
            server_with_data(inst.root)
            with admin.app.test_request_context():
                _, token = admin.tokens.make("test", "write", ("admin", True, None))
            headers = {"Authorization": f"Bearer {token}"}
            inst.sign_in()
            for host_install in (False, True):
                with mock.patch.multiple(admin.setup, HOST_INSTALL=host_install, RUN_DIR=inst.path("run")):
                    os.makedirs(inst.path("run"), exist_ok=True)
                    page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                    listed = re.search(r'<ul class="removes">(.*?)</ul>', page, re.S)
                    removes = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["removes"]
                    self.assertEqual(listed.group(1).count("<li>"), len(removes), host_install)
            self.assertIsNone(inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["moved"])
            # The move as the server's start notes it in the database (ServerState's address_moved, odq_note_address).
            kept_state("address_moved", {"from": "192.168.0.10", "to": admin.core.PUBLIC_HOST, "at": int(time.time())})
            self.assertEqual(inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["moved"]["from"], "192.168.0.10")
            # To another address than the one served, or a month old: what the page no longer says.
            kept_state("address_moved", {"from": "192.168.0.10", "to": admin.core.PUBLIC_HOST, "at": int(time.time()) - 31 * 86400})
            self.assertIsNone(inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["moved"])

    def test_on_a_host_install_it_restarts_stops_and_uninstalls(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            for action in ("restart", "stop", "uninstall", "repair", "data"):
                self.assertIn(f'action="/opendmtq/admin/server/{action}"', page, action)
            # Restart: asked of the program, and the page waits for the pages to answer again.
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                token = s["csrf"]
            r = inst.client.post("/opendmtq/admin/server/restart", data={"csrf": token})
            self.assertEqual(r.status_code, 200)
            self.assertIn('id="restart-wait"', r.get_data(as_text=True))
            self.assertTrue(os.path.exists(inst.path("run/restart.request")))

    def test_an_uninstall_needs_the_word(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                token = s["csrf"]
            r = inst.client.post("/opendmtq/admin/server/uninstall", data={"csrf": token, "confirm": "yes"})
            self.assertEqual(r.status_code, 302)
            self.assertFalse(os.path.exists(inst.path("run/uninstall.request")))
            r = inst.client.post("/opendmtq/admin/server/uninstall", data={"csrf": token, "confirm": "제거", "keep": "yes"})
            self.assertEqual(r.status_code, 200)
            self.assertIn('id="stop-wait"', r.get_data(as_text=True))
            with open(inst.path("run/uninstall.request"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"keep_data": True})

    def test_in_containers_restart_and_uninstall_are_not_there(self):
        with Install() as inst:
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                token = s["csrf"]
            self.assertEqual(inst.client.post("/opendmtq/admin/server/restart", data={"csrf": token}).status_code, 404)
            self.assertEqual(inst.client.post("/opendmtq/admin/server/uninstall", data={"csrf": token, "confirm": "uninstall"}).status_code, 404)

    def test_the_stopped_page_names_the_one_address_and_follows_the_stop(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                token = s["csrf"]
            page = inst.client.post("/opendmtq/admin/server/stop", data={"csrf": token}).get_data(as_text=True)
        self.assertIn('id="stop-wait"', page)
        self.assertIn("http://192.168.0.10/", page)
        self.assertIn('data-ping="/opendmtq/admin/setup/ping"', page)

    def last_page(self, inst, action, lang="en", **form):
        """The page the Server page's Stop or Uninstall answers with, in lang, on a host install's pages."""
        inst.sign_in()
        if lang == "ko":
            inst.client.get("/opendmtq/admin/lang?to=ko&next=/opendmtq/admin/server")
        with inst.client.session_transaction("/opendmtq/admin/") as s:
            token = s["csrf"]
        r = inst.client.post(f"/opendmtq/admin/server/{action}", data={"csrf": token, **form})
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def test_the_stopped_page_gives_the_command_to_copy_and_keeps_no_menu(self):
        # DEP-365: the command that starts it again, in a box to copy: the one on the PATH where the install made one (it
        # works in any folder), else the install's own by its path; on these last pages the bar keeps its name alone (no
        # menu, sign-out or language switch, which nothing answers once the server has stopped). Before: "./opendmtq start"
        # in a sentence, no folder, the menu still there.
        for link, command in (("/usr/local/bin/opendmtq", "opendmtq start"), (None, "/srv/My Server/opendmtq start")):
            with Install() as inst, self.host(inst), mock.patch.object(admin.lifecycle, "path_link", lambda: link), \
                    mock.patch.dict(os.environ, {"OPENDMTQ_ROOT": "/srv/My Server"}):
                for lang in ("en", "ko"):
                    page = self.last_page(inst, "stop", lang)
                    # The box's text as the copy takes it (its line breaks after slashes, <wbr>, are no text).
                    shown = command if link else "&#39;/srv/My Server/opendmtq&#39; start"
                    self.assertIn(f'<div class="copy-box"><code class="line">{shown}</code>', page.replace("<wbr>", ""), (lang, link))
                    self.assertIn("To run it again, in a terminal on the server PC:" if lang == "en" else "다시 켜려면 서버 PC의 터미널에서:", page)
                    self.assertNotIn('href="/opendmtq/admin/app"', page)
                    self.assertNotIn('class="auth-form"', page)
                    self.assertNotIn('class="lang-switch"', page)
                    self.assertIn('class="logo"', page)
        # Any other page keeps its menu.
        with Install() as inst, self.host(inst):
            inst.sign_in()
            self.assertIn('href="/opendmtq/admin/app"', inst.client.get("/opendmtq/admin/server").get_data(as_text=True))

    def test_the_removal_page_says_removed_and_the_way_back(self):
        # DEP-366: once nothing answers, "removed" (the program removes itself within seconds of the stop); with the data
        # kept, the folder it stays in and the one command into it (a host install) or the zip unpacked there again (the
        # Windows zip); the command on the PATH that the removal cannot take away by itself (sudo asks for a password) and
        # how to remove it, both in boxes to copy. Before: "is removing itself. This page was its last" for good, nothing on
        # the way back, and the page listed the command among what it removes.
        command = "curl -fsSL https://raw.githubusercontent.com/kanggu12/openDMTQ/v0.12.0/host/get.sh | OPENDMTQ_DIR=/srv/odq sh"
        with Install() as inst, self.host(inst), mock.patch.multiple(admin.lifecycle, install_kind=lambda: "host",
                                                                      link_stays=lambda: "/usr/local/bin/opendmtq"), \
                mock.patch.dict(os.environ, {"OPENDMTQ_ROOT": "/srv/odq", "OPENDMTQ_VERSION": "0.12.0-abc1234"}):
            page = self.last_page(inst, "uninstall", confirm="uninstall", keep="yes")
            self.assertIn('data-stopped="OpenDMTQ is removed from the server PC"', page)
            self.assertIn('data-stopped-lead="Its program is gone. Players cannot connect to this server until it is installed '
                          'again."', page)
            self.assertIn("The data folder and .env stay in /srv/odq.", page)
            self.assertIn(f'<code class="line">{html.escape(command, quote=True)}</code>', page.replace("<wbr>", ""))
            # A line may break after each slash of it, never inside a word (a phone's width: it is long).
            self.assertIn("raw.githubusercontent.com/<wbr>kanggu12/<wbr>openDMTQ/", page)
            self.assertIn('<code class="line">sudo rm /usr/local/bin/opendmtq</code>', page)
            self.assertIn("The command /usr/local/bin/opendmtq stays. To remove it with sudo's password", page)
            self.assertNotIn('class="auth-form"', page)
            page = self.last_page(inst, "uninstall", "ko", confirm="제거", keep="yes")
            self.assertIn('data-stopped="서버 PC에서 OpenDMTQ를 제거했습니다"', page)
            self.assertIn("데이터와 설정 위에 다시 설치하려면 서버 PC의 터미널에서:", page)
        # Everything removed: no way back to give, and nothing stays where sudo asks nothing.
        with Install() as inst, self.host(inst), mock.patch.multiple(admin.lifecycle, install_kind=lambda: "host",
                                                                      link_stays=lambda: None):
            page = self.last_page(inst, "uninstall", confirm="uninstall")
            self.assertIn('data-stopped-lead="Its program, its data and its settings are gone.', page)
            self.assertNotIn("get.sh", page)
            self.assertNotIn("sudo rm", page)
        # The Windows zip: the zip into the same folder again, in words.
        with Install() as inst, self.host(inst), mock.patch.multiple(admin.lifecycle, install_kind=lambda: "windows",
                                                                      link_stays=lambda: None):
            page = self.last_page(inst, "uninstall", confirm="uninstall", keep="yes")
            self.assertIn("unpack the Windows zip of OpenDMTQ into the same folder", page)
            self.assertNotIn("get.sh", page)

    def test_the_one_command_names_the_release_and_the_folder(self):
        # DEP-366: from the release's tag (main for a version that names none), and OPENDMTQ_DIR only for another folder
        # than get.sh's own (~/openDMTQ), quoted for the shell.
        from opendmtq_tools import manifest
        home = os.path.expanduser("~")
        self.assertEqual(manifest.one_command("0.12.0", os.path.join(home, "openDMTQ")),
                         "curl -fsSL https://raw.githubusercontent.com/kanggu12/openDMTQ/v0.12.0/host/get.sh | sh")
        self.assertEqual(manifest.one_command("", "/srv/My Server"),
                         "curl -fsSL https://raw.githubusercontent.com/kanggu12/openDMTQ/main/host/get.sh | "
                         "OPENDMTQ_DIR='/srv/My Server' sh")


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class PortMoveTest(unittest.TestCase):
    """Moving the server to another port from the Server page and the API (API-43): .env's LISTEN_PORT and the port in
    PUBLIC_HOST, from the next start; refused in words for a port another program holds, the one it is on, no port, and
    where the command line does it (the command named)."""

    def host(self, inst):
        """A host install's pages, with its .env as a server set up on 8791 has it."""
        env_file = inst.path(".env")
        with open(env_file, "w", encoding="utf-8") as f:
            f.write("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD=pw\n")
        return mock.patch.multiple(admin.setup, HOST_INSTALL=True, RUN_DIR=inst.path("run"), ENV_FILE=env_file)

    def token(self, inst):
        """A token for the API, on a server's database (the tokens' table is in it)."""
        server_with_data(inst.root)
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "write", ("admin", True, None))
        return {"Authorization": f"Bearer {token}"}

    def test_a_move_from_the_page_takes_effect_at_the_next_start(self):
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("these pages and the API are on port 8791. Players install the app again after a move.", page)
            self.assertIn('action="/opendmtq/admin/server/port"', page)
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            r = inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": "8792"})
            self.assertEqual(r.status_code, 302)
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "PUBLIC_HOST=192.168.0.10:8792\nLISTEN_PORT=8792\nADMIN_PASSWORD=pw\n")
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            # Said, and kept in sight until the next start: where it will be.
            self.assertIn("From the server's next start it answers here: http://192.168.0.10:8792/", page)
            self.assertIn("From the next start: http://192.168.0.10:8792/", page)

    def test_a_move_names_the_redirect_addresses_to_register(self):
        # Each sign-in service that knows this server by its address: the new one, and what the service says of such an address; on
        # the page in both languages, and in the API's answer.
        callback = "http://192.168.0.10:8792/opendmtq/sso/callback/"
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
            headers = self.token(inst)
            move = lambda port: inst.client.post("/opendmtq/api/v1/server/port", json={"port": port}, headers=headers).get_json()
            # A server without any: nothing to register.
            self.assertEqual(move(8792)["sign_in_addresses"], [])
            move(8791)
            with admin.core.db() as con:
                put_provider(con, "a", "Keycloak", key="keycloak", preset="keycloak", issuer="https://id.example.com/realms/main", client_id="x")
                put_provider(con, "b", "Google", key="google", position=2, preset="google", issuer="https://accounts.google.com", client_id="y")
                put_provider(con, "c", "Directory", position=3, urls=["ldaps://ldap.example.com"], base="dc=example,dc=com")
            inst.sign_in()
            for lang, words in (("en", "The redirect address of each sign-in service changes with it. People can sign in with them again once the new one is "
                                       f"registered there: Keycloak: <code>{callback}keycloak</code>, Google: <code>{callback}google</code>. Google takes only "
                                       "addresses that start with https and have a domain name, except localhost."),
                                ("ko", "서버 주소와 함께 로그인 서비스의 리디렉션 주소도 바뀝니다. 서비스마다 새 주소를 등록하면 다시 로그인할 수 있습니다: "
                                       f"Keycloak: <code>{callback}keycloak</code>, Google: <code>{callback}google</code>. Google에는 https로 시작하고 도메인 이름으로 "
                                       "된 주소만 등록할 수 있습니다(localhost는 예외).")):
                inst.client.set_cookie("opendmtq_lang", lang)
                with inst.client.session_transaction("/opendmtq/admin/") as s:
                    csrf = s["csrf"]
                inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": "8792"})
                self.assertIn(words, html.unescape(inst.client.get("/opendmtq/admin/server").get_data(as_text=True)))
            self.assertEqual(move(8793)["sign_in_addresses"], [
                {"name": "Keycloak", "return_url": callback.replace("8792", "8793") + "keycloak", "says": ""},
                {"name": "Google", "return_url": callback.replace("8792", "8793") + "google",
                 "says": "Google takes only addresses that start with https and have a domain name, except localhost."}])
            # The move taken back: the addresses are the ones that are registered.
            self.assertEqual(move(8791)["sign_in_addresses"], [])

    def test_the_card_names_the_servers_own_port_and_a_forward_to_it(self):
        # A server whose address names a router's own port (8443, forwarded to its own 8791, as the move off port 80 keeps
        # it): the card names its own port, the one the form moves, and the line under it the port the phones' app calls
        # and where it goes; where these pages open on the server PC is on its own port too; the API gives both (ADM-180;
        # before, 8443 was named as the server's port and localhost:8443, where nothing answers).
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "game.example.com:8443"), \
                mock.patch.dict(os.environ, {"LISTEN_PORT": "8791", "ADMIN_ON_PUBLIC_PORT": "no"}), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: port != 8791):
            # .env as the move off port 80 leaves it behind a router: the router's port in the address, its own beside it.
            with open(inst.path(".env"), "w", encoding="utf-8") as f:
                f.write("PUBLIC_HOST=game.example.com:8443\nLISTEN_PORT=8791\nADMIN_ON_PUBLIC_PORT=no\nADMIN_PASSWORD=pw\n")
            headers = self.token(inst)
            inst.sign_in()
            for lang, lead, line in (
                    ("en", "The game, the site, these pages and the API are on port 8791. After a move, point the router's forward at the new port.",
                     "The phones' app calls http://game.example.com:8443/, and its port 8443 is forwarded to port 8791 of this server."),
                    ("ko", "게임, 사이트, 관리자 페이지, API가 모두 8791번 포트에서 열립니다. 포트를 옮긴 다음에는 공유기의 포트 포워딩도 새 포트로 바꾸세요.",
                     "휴대폰 앱은 http://game.example.com:8443/로 접속하고, 그 8443번 포트가 이 서버의 8791번 포트로 포워딩됩니다.")):
                inst.client.set_cookie("opendmtq_lang", lang)
                page = html.unescape(inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
                self.assertIn(lead, page)
                self.assertIn(f'<p class="meta" id="port-forwarded">{line}</p>', page)
                self.assertNotIn("the API are on port 8443", page)
                self.assertNotIn("모두 8443번 포트에서", page)
                self.assertIn('placeholder="8791"', page)
                self.assertIn("http://localhost:8791/opendmtq/admin/", page)
                self.assertNotIn("localhost:8443", page)
            got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
            self.assertEqual((got["port"], got["public_port"], got["address"]), (8791, 8443, "http://game.example.com:8443/"))
            # The form takes the server's own port as the one it is on (before, it was taken for another program's).
            r = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8791}, headers=headers)
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "same_port"))
        # Where the address names the server's own port: the card as it was, no line under it, both the same in the API.
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.dict(os.environ, {"LISTEN_PORT": "8791"}):
            headers = self.token(inst)
            inst.sign_in()
            page = html.unescape(inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
            self.assertIn("The game, the site, these pages and the API are on port 8791. Players install the app again after a move.", page)
            self.assertNotIn('id="port-forwarded"', page)
            got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
            self.assertEqual((got["port"], got["public_port"]), (8791, 8791))

    def test_what_is_refused_is_said(self):
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"):
            headers = self.token(inst)
            with mock.patch.object(admin.lifecycle, "port_free", lambda port: False):
                taken = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8792}, headers=headers)
            self.assertEqual((taken.status_code, taken.get_json()["error"]["code"]), (409, "port_taken"))
            self.assertIn("Port 8792 is taken on the server PC by another program", taken.get_json()["error"]["message"])
            # A port below 1024 that this computer keeps from the server's user: said so, never as another program's.
            with mock.patch.object(admin.lifecycle, "port_free", lambda port: False), \
                    mock.patch.object(admin.lifecycle, "port_allowed", lambda port: False):
                kept = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 80}, headers=headers)
            self.assertEqual((kept.status_code, kept.get_json()["error"]["code"]), (409, "port_not_allowed"))
            self.assertIn("keeps ports below 1024, port 80 among them", kept.get_json()["error"]["message"])
            same = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8791}, headers=headers)
            self.assertEqual(same.get_json()["error"]["code"], "same_port")
            bad = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 70000}, headers=headers)
            self.assertEqual((bad.status_code, bad.get_json()["error"]["code"]), (400, "bad_port"))
            # Nothing written by any of them.
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertIn("LISTEN_PORT=8791", f.read())
            with mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
                moved = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8792}, headers=headers)
            self.assertEqual(moved.get_json(), {"port": 8792, "address": "http://192.168.0.10:8792/", "from_next_start": True,
                                                "new_app": True, "router": None, "sign_in_addresses": []})
            self.assertEqual(inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["next_address"], "http://192.168.0.10:8792/")

    def test_a_move_off_port_80_is_shown_until_it_is_done_and_the_owners_port_80_is_kept(self):
        # At its first start with this version a server set up on port 80 moved to 8791 (cli/opendmtq_cli/env.py): the
        # Server page and the Status page show it, with the wait lamp, on every visit until the owner's Done (the page's
        # or the API's) or a month after the move; the API names the port it left each time (ADM-225; before, it was said
        # once, under the lamp for "all is well", and never on the Status page). The page's own move to port 80 is the
        # owner's choice, which the next start keeps (PORT_80=chosen).
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
            headers = self.token(inst)
            # The move as the start's migrations keep it in the database (ServerState's port_moved).
            kept_state("port_moved", {"from": 80, "to": 8791, "address": "192.168.0.10:8791", "at": int(time.time()) - 86400,
                                      "said": ["start", "status"]})
            inst.sign_in()
            words = "The server moved from port 80 to 8791 at its first start with this version: http://192.168.0.10:8791/."
            for _ in range(2):
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                self.assertRegex(page, r'<div class="setup-state moved-80" id="moved-80"><span class="lamp wait"></span><p>'
                                 + re.escape(words))
                self.assertIn(words, inst.client.get("/opendmtq/admin/").get_data(as_text=True))
                got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
                self.assertEqual((got["moved_from"], got["move_off_80"]["to"], got["move_off_80"]["router"]), (80, 8791, None))
                self.assertTrue(got["move_off_80"]["words"].startswith(words))
                status = inst.client.get("/opendmtq/api/v1/status", headers=headers).get_json()
                self.assertIn(words, json.dumps(status, ensure_ascii=False))
            # Done, on the page: gone from both pages and from the API; the port it left is still named.
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            self.assertEqual(inst.client.post("/opendmtq/admin/server/moved-80", data={"csrf": csrf}).status_code, 302)
            self.assertNotIn('id="moved-80"', inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
            self.assertNotIn(words, inst.client.get("/opendmtq/admin/").get_data(as_text=True))
            got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
            self.assertEqual((got["moved_from"], got["move_off_80"]), (80, None))
            # The API's Done, on a notice open again; then nothing open to close.
            kept_state("port_moved", {"from": 80, "to": 8791, "address": "192.168.0.10:8791", "at": int(time.time())})
            self.assertEqual(inst.client.post("/opendmtq/api/v1/server/moved-80/close", headers=headers).get_json(), {"closed": True})
            r = inst.client.post("/opendmtq/api/v1/server/moved-80/close", headers=headers)
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (404, "no_move"))
            # A month after the move: no longer shown, Done or not.
            kept_state("port_moved", {"from": 80, "to": 8791, "address": "192.168.0.10:8791", "at": int(time.time()) - 31 * 86400})
            self.assertNotIn('id="moved-80"', inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": "80"})
            with open(inst.path(".env"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "PUBLIC_HOST=192.168.0.10\nLISTEN_PORT=80\nADMIN_PASSWORD=pw\nPORT_80=chosen\n")

    def test_a_move_off_port_80_behind_a_router_says_where_its_forward_goes(self):
        # An exposed server moved off port 80: its public port moved with its own (a new forward of the new port, in place
        # of the forward of port 80), or it was the router's own and stays with the address, its forward going on to the
        # new port (DEP-91, ADM-176, ADM-225); in both languages, on every visit until Done.
        cases = (({"from": 80, "to": 8791, "address": "game.example.com:8791"},
                  "The server moved from port 80 to 8791 at its first start with this version: http://game.example.com:8791/. "
                  "Phones install the app again from that address, and PCs connect to it. "
                  "On the router, forward TCP 8791 to port 8791 of the server PC, in place of the forward of TCP 80.",
                  "이 버전으로 처음 시작할 때 서버가 80번 포트에서 8791번 포트로 옮겨졌습니다: http://game.example.com:8791/. "
                  "휴대폰은 이 주소에서 앱을 다시 설치하고, PC는 이 주소로 연결합니다. "
                  "공유기에서 TCP 80번 포트 포워딩 대신 TCP 8791번 포트를 서버 PC의 8791번 포트로 포워딩하세요."),
                 ({"from": 80, "to": 8791, "address": "game.example.com:8443"},
                  "The server moved from port 80 to 8791 at its first start with this version; its address stays "
                  "http://game.example.com:8443/. On the router, forward TCP 8443 to port 8791 of the server PC in place of port 80.",
                  "이 버전으로 처음 시작할 때 서버가 80번 포트에서 8791번 포트로 옮겨졌습니다. 주소는 http://game.example.com:8443/ "
                  "그대로입니다. 공유기에서 TCP 8443번 포트를 서버 PC의 80번 포트 대신 8791번 포트로 포워딩하세요."))
        for moved, english, korean in cases:
            for lang, words in (("en", english), ("ko", korean)):
                with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", moved["address"]):
                    kept_state("port_moved", dict(moved, at=int(time.time()), said=["start"]))
                    inst.client.set_cookie("opendmtq_lang", lang)
                    inst.sign_in()
                    for _ in range(2):
                        page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                        shown = re.search(r'<div class="setup-state moved-80" id="moved-80"><span class="lamp wait"></span><p>(.*?)</p>',
                                          page, re.S)
                        self.assertIsNotNone(shown, lang)
                        self.assertEqual(shown.group(1), words)

    def moved_behind_a_router(self, public_host, new_port, lang="en"):
        """A host install whose internet address is public_host, its own port 8791, moved on the Server page to new_port:
        (.env after, what the page said, the page after, the API's answer to the same move made again)."""
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", public_host), \
                mock.patch.dict(os.environ, {"LISTEN_PORT": "8791", "ADMIN_ON_PUBLIC_PORT": "no"}), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
            env_text = f"PUBLIC_HOST={public_host}\nLISTEN_PORT=8791\nADMIN_ON_PUBLIC_PORT=no\nADMIN_PASSWORD=pw\n"
            with open(inst.path(".env"), "w", encoding="utf-8") as f:
                f.write(env_text)
            headers = self.token(inst)
            inst.client.set_cookie("opendmtq_lang", lang)
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            said = html.unescape(inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": str(new_port)},
                                                  follow_redirects=True).get_data(as_text=True))
            with open(inst.path(".env"), encoding="utf-8") as f:
                env_after = f.read()
            got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
            with open(inst.path(".env"), "w", encoding="utf-8") as f:
                f.write(env_text)
            answer = inst.client.post("/opendmtq/api/v1/server/port", json={"port": new_port}, headers=headers).get_json()
        return env_after, said, got, answer

    def test_a_move_of_an_internet_address_names_the_routers_new_forward(self):
        # An address the internet reaches through a router, on the server's own port: the move takes the address with it,
        # and the router now forwards the new port (DEP-113; before, the page and the host's command line said nothing of it).
        env_after, said, got, answer = self.moved_behind_a_router("game.example.com:8791", 9000)
        self.assertIn("PUBLIC_HOST=game.example.com:9000\nLISTEN_PORT=9000\n", env_after)
        self.assertIn("Saved. From the server's next start it answers here: http://game.example.com:9000/ (these pages under "
                      "/opendmtq/admin/). Restart above to move it now. On the router, forward TCP 9000 to port 9000 of the "
                      "server PC, in place of the forward of TCP 8791.", said)
        self.assertEqual((got["next_address"], got["next_port"]), ("http://game.example.com:9000/", 9000))
        self.assertEqual(answer, {"port": 9000, "address": "http://game.example.com:9000/", "from_next_start": True, "new_app": True,
                                  "router": {"public": 9000, "to": 9000, "was": 8791}, "sign_in_addresses": []})
        _, said, _, _ = self.moved_behind_a_router("game.example.com:8791", 9000, lang="ko")
        self.assertIn("공유기에서 TCP 8791번 포트 포워딩 대신 TCP 9000번 포트를 서버 PC의 9000번 포트로 포워딩하세요.", said)
        # A local network address has no router between: nothing of one.
        env_after, said, _, answer = self.moved_behind_a_router("192.168.0.10:8791", 9000)
        self.assertNotIn("router", said.lower())
        self.assertIsNone(answer["router"])

    def test_a_routers_own_port_in_the_address_stays_at_a_move(self):
        # game.example.com:8443 forwarded to the server's own 8791 (as the move off port 80 keeps it): a move to 9000 moves
        # LISTEN_PORT alone; the address and the app phones have stay, and the router's forward of 8443 goes to 9000
        # (DEP-113; before, it wrote game.example.com:9000, built the app again for it, and said nothing of 8443's forward).
        env_after, said, got, answer = self.moved_behind_a_router("game.example.com:8443", 9000)
        self.assertIn("PUBLIC_HOST=game.example.com:8443\nLISTEN_PORT=9000\n", env_after)
        self.assertIn("Saved. From the server's next start it listens on port 9000; its address stays "
                      "http://game.example.com:8443/, and phones keep the app they have. Restart above to move it now. On the "
                      "router, forward TCP 8443 to port 9000 of the server PC in place of port 8791.", said)
        self.assertIn('<span class="lamp wait"></span>From the next start: port 9000, at the same address</p>', said)
        self.assertEqual((got["next_address"], got["next_port"]), (None, 9000))
        self.assertEqual(answer, {"port": 9000, "address": "http://game.example.com:8443/", "from_next_start": True, "new_app": False,
                                  "router": {"public": 8443, "to": 9000, "was": 8791}, "sign_in_addresses": []})
        _, said, _, _ = self.moved_behind_a_router("game.example.com:8443", 9000, lang="ko")
        self.assertIn("저장했습니다. 서버가 다음에 시작하면 9000번 포트에서 열리고, 주소는 http://game.example.com:8443/ 그대로라 "
                      "휴대폰은 지금 앱을 그대로 씁니다. 바로 옮기려면 위에서 다시 시작하세요. 공유기에서 TCP 8443번 포트를 서버 PC의 "
                      "8791번 포트 대신 9000번 포트로 포워딩하세요.", said)

    def test_the_port_and_the_name_it_runs_with_take_a_waiting_change_back(self):
        # A move or a new name waiting for the next start, then the port or the name the server runs with: the change is
        # taken back and said so, nothing new at the next start (ADM-226; before, it said "Saved ... restart above to
        # apply").
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.dict(os.environ, {"LISTEN_PORT": "8791", "SERVER_NAME": ""}), \
                mock.patch.object(admin.lifecycle, "port_free", lambda port: True):
            headers = self.token(inst)
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            for lang, port_words, name_words in (
                    ("en", "The move waiting for the next start is cancelled: the server stays on port 8791, at http://192.168.0.10:8791/.",
                     "The name change waiting for the next start is cancelled: the app stays TECHNIKA Q (192.168.0.10:8791)."),
                    ("ko", "예약된 포트 변경을 취소했습니다. 서버는 지금처럼 8791번 포트로 http://192.168.0.10:8791/에서 열립니다.",
                     "예약된 이름 변경을 취소했습니다. 앱 이름은 지금처럼 TECHNIKA Q (192.168.0.10:8791)입니다.")):
                inst.client.set_cookie("opendmtq_lang", lang)
                # The move's own answer read, as a browser reads it on the page it comes back to.
                inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": "9000"}, follow_redirects=True)
                page = html.unescape(inst.client.post("/opendmtq/admin/server/port", data={"csrf": csrf, "port": "8791"},
                                                      follow_redirects=True).get_data(as_text=True))
                self.assertIn(port_words, page, lang)
                self.assertNotIn("Restart above", page)
                inst.client.post("/opendmtq/admin/server/name", data={"csrf": csrf, "name": "Den"}, follow_redirects=True)
                page = html.unescape(inst.client.post("/opendmtq/admin/server/name", data={"csrf": csrf, "name": ""},
                                                      follow_redirects=True).get_data(as_text=True))
                self.assertIn(name_words, page, lang)
                with open(inst.path(".env"), encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\n", text)
                got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
                self.assertEqual((got["next_address"], got["next_port"], got["next_name"]), (None, None, None))
            # The API's answers the same: nothing from the next start.
            inst.client.post("/opendmtq/api/v1/server/port", json={"port": 9000}, headers=headers)
            back = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8791}, headers=headers).get_json()
            self.assertEqual((back["from_next_start"], back["router"]), (False, None))
            inst.client.post("/opendmtq/api/v1/server/name", json={"name": "Den"}, headers=headers)
            self.assertFalse(inst.client.post("/opendmtq/api/v1/server/name", json={"name": ""}, headers=headers).get_json()["from_next_start"])

    def test_in_containers_the_command_line_does_it(self):
        with Install() as inst:
            r = inst.client.post("/opendmtq/api/v1/server/port", json={"port": 8792}, headers=self.token(inst))
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "by_command"))
            self.assertIn("./opendmtq port <port>", r.get_json()["error"]["message"])
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("./opendmtq port &lt;port&gt;", page)
            self.assertNotIn('action="/opendmtq/admin/server/port"', page)

    def test_on_kubernetes_the_command_moves_the_service_with_the_address(self):
        # The release's own values stay under --reuse-values, a router.service.port 80 of a values file from before 0.11.0
        # among them: the command names the Service's port with the address's, or the Service's alone where the address
        # names a port forwarded to it (DEP-110; before, it set publicHost alone, and the Service went back to 80). The page,
        # GET /server's commands and the setup's change of address say the same.
        own = "helm upgrade opendmtq <chart> -n games --reuse-values --set publicHost=game.example.com:<port> --set router.service.port=<port>"
        alone = "helm upgrade opendmtq <chart> -n games --reuse-values --set router.service.port=<port>"
        for public, listen, command in (("game.example.com:8791", "8791", own), ("game.example.com:8443", "8791", alone)):
            with Install() as inst, mock.patch.object(admin.setup, "IN_KUBERNETES", True), \
                    mock.patch.object(admin.core, "PUBLIC_HOST", public), \
                    mock.patch.dict(os.environ, {"LISTEN_PORT": listen, "POD_NAMESPACE": "games"}):
                headers = self.token(inst)
                inst.sign_in()
                page = html.unescape(inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
                self.assertIn(f'<pre class="log cmd">{command}</pre>', page, public)
                self.assertEqual(inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()["commands"]["port"],
                                 command)
                setup_page = html.unescape(inst.client.get("/opendmtq/admin/setup?step=address").get_data(as_text=True))
                self.assertIn(f"--set publicHost=<address>:{public.rsplit(':', 1)[1]} --set router.service.port={listen}</pre>",
                              setup_page, public)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class AppNameTest(unittest.TestCase):
    """The app's name (TECHNIKA Q and the server's name) from the Server page and the API (ADM-196, API-96): SERVER_NAME in
    .env, from the next start, when the app is built again with it; refused in words for what .env or the app cannot
    take and the name it has already, and where the command line does it (the command named)."""

    def host(self, inst, env_text="PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD=pw\n"):
        """A host install's pages, with its .env as a server set up on 8791 has it."""
        env_file = inst.path(".env")
        with open(env_file, "w", encoding="utf-8") as f:
            f.write(env_text)
        return mock.patch.multiple(admin.setup, HOST_INSTALL=True, RUN_DIR=inst.path("run"), ENV_FILE=env_file)

    def token(self, inst):
        """A token for the API, on a server's database (the tokens' table is in it)."""
        server_with_data(inst.root)
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "write", ("admin", True, None))
        return {"Authorization": f"Bearer {token}"}

    def env(self, inst):
        with open(inst.path(".env"), encoding="utf-8") as f:
            return f.read()

    def test_a_new_name_from_the_page_takes_effect_at_the_next_start(self):
        with Install() as inst, self.host(inst), mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), \
                mock.patch.dict(os.environ, {"SERVER_NAME": ""}):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            # What phones show now, and the form with the address standing in for a name not given.
            self.assertIn("The app's name on phones: TECHNIKA Q (192.168.0.10:8791)", page)
            self.assertIn('action="/opendmtq/admin/server/name"', page)
            self.assertIn('placeholder="192.168.0.10:8791"', page)
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                csrf = s["csrf"]
            r = inst.client.post("/opendmtq/admin/server/name", data={"csrf": csrf, "name": "  Living Room "})
            self.assertEqual((r.status_code, r.headers["Location"].rsplit("/", 1)[-1]), (302, "server#name"))
            self.assertEqual(self.env(inst), "PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD=pw\nSERVER_NAME=Living Room\n")
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            # Said, and kept in sight until the next start, the field holding the name to come.
            self.assertIn("Saved. The app is called TECHNIKA Q (Living Room) from the server's next start", page)
            self.assertIn("From the next start: TECHNIKA Q (Living Room)", page)
            self.assertIn('value="Living Room"', page)
            # In the log of changes, in words.
            log = admin_db.changes(inst.db)[::-1]
            self.assertEqual((log[0]["what"], log[0]["target"]), ("server:name", "TECHNIKA Q (192.168.0.10:8791) > TECHNIKA Q (Living Room)"))
            # The server started again with it: nothing waits any more.
            with mock.patch.dict(os.environ, {"SERVER_NAME": "Living Room"}):
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                self.assertIn("The app's name on phones: TECHNIKA Q (Living Room)", page)
                self.assertNotIn("From the next start:", page)
                # Back to none: the address names the app again.
                inst.client.post("/opendmtq/admin/server/name", data={"csrf": csrf, "name": ""})
                self.assertIn("SERVER_NAME=\n", self.env(inst))
                self.assertIn("From the next start: TECHNIKA Q (192.168.0.10:8791)", inst.client.get("/opendmtq/admin/server").get_data(as_text=True))

    def test_what_is_refused_is_said_and_the_api_does_the_same(self):
        # A server started with the name its .env gives it.
        with Install() as inst, self.host(inst, "PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nSERVER_NAME=Den\n"), \
                mock.patch.object(admin.core, "PUBLIC_HOST", "192.168.0.10:8791"), mock.patch.dict(os.environ, {"SERVER_NAME": "Den"}):
            headers = self.token(inst)
            for name in ('My "server"', "a$b", "x#y", "back\\slash", "tick`", "x" * 81, "line\nbreak"):
                r = inst.client.post("/opendmtq/api/v1/server/name", json={"name": name}, headers=headers)
                self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (400, "bad_name" if len(name) <= 80 else "bad_field"), name)
            same = inst.client.post("/opendmtq/api/v1/server/name", json={"name": "Den"}, headers=headers)
            self.assertEqual((same.status_code, same.get_json()["error"]["code"]), (409, "same_name"))
            self.assertIn("The app is called TECHNIKA Q (Den) already.", same.get_json()["error"]["message"])
            # Nothing written by any of them.
            self.assertEqual(self.env(inst), "PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nSERVER_NAME=Den\n")
            renamed = inst.client.post("/opendmtq/api/v1/server/name", json={"name": "거실 서버"}, headers=headers)
            self.assertEqual(renamed.get_json(), {"name": "거실 서버", "app_name": "TECHNIKA Q (거실 서버)", "from_next_start": True})
            got = inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
            self.assertEqual((got["name"], got["app_name"], got["next_name"]), ("Den", "TECHNIKA Q (Den)", "거실 서버"))
            # The page refuses the same in its words, under the field, before anything is sent (pattern and maxlength).
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertRegex(page, r'name="name" maxlength="80" pattern="[^"]+" [^>]*data-bad="A name here is at most 80 characters')

    def test_in_containers_the_command_line_does_it(self):
        with Install() as inst:
            r = inst.client.post("/opendmtq/api/v1/server/name", json={"name": "Den"}, headers=self.token(inst))
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "by_command"))
            self.assertIn("./opendmtq name <name>", r.get_json()["error"]["message"])
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("./opendmtq name &lt;name&gt;", page)
            self.assertNotIn('action="/opendmtq/admin/server/name"', page)
            with mock.patch.object(admin.setup, "IN_KUBERNETES", True):
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("--reuse-values --set serverName=&lt;name&gt;", page)

    def test_the_app_page_leads_to_the_server_page_for_it(self):
        # The App page no longer says to edit .env: where the name comes from, and the Server page that changes it.
        with Install() as inst, self.host(inst):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/app").get_data(as_text=True)
            self.assertIn('set on the <a href="/opendmtq/admin/server#name">Server</a> page.', page)
            self.assertNotIn("SERVER_NAME", page)
            self.assertNotIn("<code>.env</code>", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class WithoutTheProgramTest(unittest.TestCase):
    """A host install's pages started without its program's run folder or .env (by hand, as the pages' suite once did):
    each card says where it is done, the install's own command, never a lead with nothing after it (ADM-197)."""

    def test_each_card_names_the_installs_own_command(self):
        for kind, cli in (("host", "opendmtq"), ("windows", "OpenDMTQ.exe")):
            with Install() as inst, mock.patch.multiple(admin.setup, HOST_INSTALL=True, RUN_DIR="", ENV_FILE=""), \
                    mock.patch.object(admin.lifecycle, "install_kind", lambda kind=kind: kind):
                inst.sign_in()
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            for command in (f"{cli} uninstall", f"{cli} port &lt;port&gt;", f"{cli} name &lt;name&gt;", f"{cli} password"):
                self.assertIn(command, page, kind)
            # The uninstall card's list, with the command after it.
            self.assertRegex(page, r'<ul class="removes">.*?</ul>\s*<pre class="log cmd">' + re.escape(f"{cli} uninstall"), kind)
            self.assertNotIn('action="/opendmtq/admin/server/restart"', page)
            if kind == "host":
                self.assertIn("opendmtq stop\nopendmtq restart", page)
                self.assertIn("the first command stops the server, the second restarts it:", page)
            else:
                self.assertIn("closing the server's window stops it, and OpenDMTQ.exe starts it again.", page)
            # The folder it would remove, which these pages do not know here: said without an empty name.
            self.assertIn("<li>Its folder, with everything in it</li>", page, kind)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OwnerPasswordTest(unittest.TestCase):
    """The owner's password on the Server page and the API (ADM-124, API-54): on a host install and the Windows bundle,
    written to .env and taken at once, the owner's sign-in for the site written again with it, this sign-in kept and the
    owner's others ended; only the owner changes it; with Docker Compose and Kubernetes the commands that do it."""

    NEW = "Xk3vQ9pLm2Rt7w"

    def host(self, inst):
        """A host install's pages, with its .env as a server set up on 8791 has it."""
        env_file = inst.path(".env")
        with open(env_file, "w", encoding="utf-8") as f:
            f.write("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD=pw\n")
        return mock.patch.multiple(admin.setup, HOST_INSTALL=True, RUN_DIR=inst.path("run"), ENV_FILE=env_file)

    def post(self, inst, client, password, again=None):
        """The Server page's form, as the owner's browser sends it."""
        with client.session_transaction("/opendmtq/admin/") as s:
            csrf = s["csrf"]
        return client.post("/opendmtq/admin/server/password",
                           data={"csrf": csrf, "password": password, "password2": password if again is None else again})

    def env(self, inst):
        with open(inst.path(".env"), encoding="utf-8") as f:
            return f.read()

    def test_changed_here_and_taken_at_once(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            # A second browser of the owner's, signed in before the change.
            other = admin.app.test_client()
            self.assertEqual(other.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"}).status_code, 302)
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn('id="password"', page)
            self.assertIn('action="/opendmtq/admin/server/password"', page)
            r = self.post(inst, inst.client, self.NEW)
            self.assertEqual((r.status_code, r.headers["Location"].endswith("/opendmtq/admin/server#password")), (302, True))
            # In .env, the rest of it as it was; taken by this service now.
            self.assertEqual(self.env(inst), f"PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nADMIN_PASSWORD={self.NEW}\n")
            self.assertEqual(admin.core.PASSWORD, self.NEW)
            # The owner's sign-in for the players' site, written again with the new one (ServerKey owner).
            stored = json.loads(admin_db.secret(inst.db, "owner"))["pass"]
            self.assertTrue(admin.auth.account_pass_ok(stored, self.NEW))
            self.assertFalse(admin.auth.account_pass_ok(stored, "pw"))
            # This sign-in goes on, with the words of what was done; the other one ended, and says why.
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("The owner's password is changed: <code>admin</code> signs in with the new one", page)
            ended = other.get("/opendmtq/admin/")
            self.assertEqual(ended.status_code, 302)
            self.assertIn("/opendmtq/admin/login", ended.headers["Location"])
            self.assertIn("your account was changed", other.get(ended.headers["Location"]).get_data(as_text=True))
            # The old password signs in no more, the new one does.
            fresh = admin.app.test_client()
            self.assertEqual(fresh.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"}).status_code, 200)
            self.assertEqual(fresh.post("/opendmtq/admin/login", data={"name": "admin", "password": self.NEW}).status_code, 302)
            # In the log of changes, without the password.
            notes = [c for c in admin_db.changes(inst.db) if c["what"] == "server:password"]
            self.assertEqual([c["target"] for c in notes], ["admin"])
            self.assertNotIn(self.NEW, json.dumps(admin_db.changes(inst.db)))

    def test_an_owners_sign_in_from_before_ends_too(self):
        # A sign-in an older version made keeps no stamp of the password: it ends with a change made after it began.
        with Install() as inst, self.host(inst):
            inst.sign_in()
            old = admin.app.test_client()
            old.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"})
            with old.session_transaction("/opendmtq/admin/") as s:
                del s["pw"]
            self.assertEqual(old.get("/opendmtq/admin/").status_code, 200)
            # The change at least a second after it began.
            with mock.patch("time.time", return_value=time.time() + 5):
                self.post(inst, inst.client, self.NEW)
            self.assertEqual(old.get("/opendmtq/admin/").status_code, 302)

    def test_what_is_refused_is_said_and_nothing_changes(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            for password, again, words in (("short", None, "10 to 64 characters"), ("Xk3vQ9pL$m2Rt7w", None, "10 to 64 characters"),
                                           ("with a space here", None, "10 to 64 characters"), (self.NEW, "Xk3vQ9pLm2Rt7x", "not the same"),
                                           ("", None, "Type the new password")):
                self.post(inst, inst.client, password, again)
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                self.assertIn(words, page, password)
                self.assertIn("ADMIN_PASSWORD=pw\n", self.env(inst), password)
                self.assertEqual(admin.core.PASSWORD, "pw")

    def test_only_the_owner(self):
        with Install() as inst, self.host(inst):
            server_with_data(inst.root)
            # An account with admin rights opens these pages, but the owner's password is not its to change.
            self.assertTrue(admin.auth.account_create("keeper", "keeper-password-1", "", True))
            keeper = admin.app.test_client()
            self.assertEqual(keeper.post("/opendmtq/admin/login", data={"name": "keeper", "password": "keeper-password-1"}).status_code, 302)
            page = keeper.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("Only the owner changes it", page)
            self.assertNotIn('action="/opendmtq/admin/server/password"', page)
            self.post(inst, keeper, self.NEW)
            self.assertIn("ADMIN_PASSWORD=pw\n", self.env(inst))
            # Its token cannot either; the owner's can, and still works afterwards.
            with admin.app.test_request_context():
                _, theirs = admin.tokens.make("theirs", "write", ("keeper", False, admin.auth.account_find("keeper")["created_at"]))
                _, owners = admin.tokens.make("owners", "write", ("admin", True, None))
            refused = inst.client.post("/opendmtq/api/v1/server/password", json={"password": self.NEW}, headers={"Authorization": f"Bearer {theirs}"})
            self.assertEqual((refused.status_code, refused.get_json()["error"]["code"]), (403, "owner_only"))
            self.assertIn("ADMIN_PASSWORD=pw\n", self.env(inst))
            done = inst.client.post("/opendmtq/api/v1/server/password", json={"password": self.NEW}, headers={"Authorization": f"Bearer {owners}"})
            self.assertEqual((done.status_code, done.get_json()), (200, {"changed": True, "user": "admin"}))
            self.assertIn(f"ADMIN_PASSWORD={self.NEW}\n", self.env(inst))
            self.assertEqual(inst.client.get("/opendmtq/api/v1/server", headers={"Authorization": f"Bearer {owners}"}).status_code, 200)
            bad = inst.client.post("/opendmtq/api/v1/server/password", json={"password": "a$b"}, headers={"Authorization": f"Bearer {owners}"})
            self.assertEqual((bad.status_code, bad.get_json()["error"]["code"]), (400, "bad_password"))

    def test_a_restart_of_the_admin_service_keeps_the_new_password(self):
        # The host program starts a stopped admin service again with the settings it read at its own start: the service
        # takes the owner's password from .env as it is now, not the one it was handed. Before, the old one came back, and
        # the service wrote it into the site's copy too.
        with Install() as inst, self.host(inst):
            inst.sign_in()
            self.post(inst, inst.client, self.NEW)
            handed = {"OPENDMTQ_HOST_INSTALL": "yes", "OPENDMTQ_ENV_FILE": inst.path(".env"), "ADMIN_PASSWORD": "pw"}
            # The service's own start, in a process of its own, with what the host program hands it.
            here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            folders = {"OPENDMTQ_DB": inst.path("state/dmtq.db3"), "OPENDMTQ_LOGS": inst.path("logs"),
                       "OPENDMTQ_BACKUPS": inst.path("backups"), "OPENDMTQ_APK": inst.path("apk"), "OPENDMTQ_RUN": inst.path("run")}
            # Its start's work (the database prepared, then the owner's account for the site written) waited for.
            start = ("import sys; sys.path.insert(0, sys.argv[1]); from opendmtq_tools import admin; "
                     "admin.core._prepared.wait(60); print(admin.core.PASSWORD)")
            r = subprocess.run([sys.executable, "-I", "-B", "-c", start, here], env={**os.environ, **folders, **handed},
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.stdout.strip().splitlines()[-1:], [self.NEW], r.stderr[-2000:])
            # The site's copy written with the new one, not the old (ServerKey owner, which the site reads).
            self.assertTrue(admin.auth.account_pass_ok(json.loads(admin_db.secret(inst.db, "owner"))["pass"], self.NEW))
            with mock.patch.dict(os.environ, handed):
                self.assertEqual(admin.core.configured_password(), self.NEW)
            # .env as Notepad and a hand may leave it: a byte order mark, export, quotes; the last line that sets it.
            with open(inst.path(".env"), "w", encoding="utf-8") as f:
                f.write("\ufeffADMIN_PASSWORD=first-one-1\nexport ADMIN_PASSWORD=\"second one 2\"\n")
            with mock.patch.dict(os.environ, handed):
                self.assertEqual(admin.core.configured_password(), "second one 2")
            # Docker Compose and Kubernetes start the service anew with .env's or the Secret's: what it is handed.
            with mock.patch.dict(os.environ, {"ADMIN_PASSWORD": "handed-one-1", "OPENDMTQ_HOST_INSTALL": ""}):
                self.assertEqual(admin.core.configured_password(), "handed-one-1")

    def test_what_cannot_be_written_puts_back_what_was(self):
        with Install() as inst, self.host(inst):
            inst.sign_in()
            # .env cannot be written (a full disk): refused in words, nothing changed.
            def no_room(updates):
                raise OSError(28, "No space left on device")
            with mock.patch.object(admin.setup, "save_env", no_room):
                self.post(inst, inst.client, self.NEW)
            self.assertIn("The password was not changed: .env could not be written", inst.client.get("/opendmtq/admin/server").get_data(as_text=True))
            self.assertEqual(admin.core.PASSWORD, "pw")
            # The site's copy (ServerKey owner) cannot be written: refused in words, .env and these pages as they were.
            with mock.patch.object(admin.auth, "owner_file_write", lambda: "failed"):
                self.post(inst, inst.client, self.NEW)
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("The password was not changed", page)
            self.assertIn("ADMIN_PASSWORD=pw\n", self.env(inst))
            self.assertEqual(admin.core.PASSWORD, "pw")
            # The settings' file cannot take the moment of the change: the change stands, and this sign-in goes on.
            def full(**changes):
                raise OSError(28, "No space left on device")
            with mock.patch.object(admin.core, "save_settings", full):
                r = self.post(inst, inst.client, self.NEW)
            self.assertEqual(r.status_code, 302)
            self.assertIn(f"ADMIN_PASSWORD={self.NEW}\n", self.env(inst))
            page = inst.client.get("/opendmtq/admin/server")
            self.assertEqual(page.status_code, 200)
            self.assertIn("password is changed", page.get_data(as_text=True))

    def test_two_changes_of_env_at_once_both_stay(self):
        # Two writers of .env in this service at the same moment (the Server page's port and password from two browsers):
        # both changes stay. Before, each wrote the file as it had read it, and one change was lost.
        with Install() as inst, self.host(inst):
            gate = threading.Barrier(2)
            real_open = open

            def reading(path, *args, **kwargs):
                # Both writers held where they read .env, should they read it at once.
                if path == admin.setup.ENV_FILE and not args and kwargs.get("encoding") == "utf-8-sig":
                    try:
                        gate.wait(timeout=0.5)
                    except threading.BrokenBarrierError:
                        pass
                return real_open(path, *args, **kwargs)
            with mock.patch.object(admin.setup, "open", reading, create=True):
                one = threading.Thread(target=admin.setup.save_env, args=({"FIRST_KEY": "one"},))
                two = threading.Thread(target=admin.setup.save_env, args=({"SECOND_KEY": "two"},))
                one.start()
                two.start()
                one.join()
                two.join()
            text = self.env(inst)
            self.assertIn("FIRST_KEY=one\n", text)
            self.assertIn("SECOND_KEY=two\n", text)
            # No writer's file left beside it.
            self.assertEqual([n for n in os.listdir(inst.root) if n.startswith(".env.")], [])

    def test_sign_out_everywhere_else_ends_the_admin_pages_sign_ins(self):
        # The site's MY PAGE writes the moment from which the account's sign-ins count (signed_out_at; the owner's in
        # ServerKey owner_signed_out_at, owner-signed-out beside the database until 0.12.0): its sign-ins to these pages
        # made before it end too.
        with Install() as inst, self.host(inst):
            server_with_data(inst.root)
            self.assertTrue(admin.auth.account_create("keeper", "keeper-password-1", "", True))
            keeper = admin.app.test_client()
            keeper.post("/opendmtq/admin/login", data={"name": "keeper", "password": "keeper-password-1"})
            self.assertEqual(keeper.get("/opendmtq/admin/").status_code, 200)
            inst.sign_in()
            self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 200)
            with sqlite3.connect(inst.path("state/dmtq.db3")) as con:
                con.execute("UPDATE SiteUser SET signed_out_at = ? WHERE name = 'keeper'", (int(time.time()) + 1,))
            self.assertEqual(keeper.get("/opendmtq/admin/").status_code, 302)
            # The owner's own, as MY PAGE writes it (its row, the moment as text); a sign-in made after it goes on.
            admin_db.run(inst.db, "INSERT INTO ServerKey (name, secret, made_at) VALUES ('owner_signed_out_at', ?, 1)",
                         (str(int(time.time()) + 1),))
            self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 302)
            later = admin.app.test_client()
            with mock.patch("time.time", return_value=time.time() + 5):
                later.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"})
                self.assertEqual(later.get("/opendmtq/admin/").status_code, 200)

    def test_a_password_changed_outside_these_pages_ends_the_owners_older_sign_ins(self):
        # The command line's password (./opendmtq password, opendmtq password on the server PC) or a hand changes .env, and
        # the service starts again: the site's copy written over the old one, and the moment noted, so that an owner's
        # sign-in without the password's stamp (an older version's) ends too. Before, nothing noted it.
        with Install() as inst:
            inst.sign_in()
            with inst.client.session_transaction("/opendmtq/admin/") as s:
                # As an older version's sign-in: no stamp of the password, begun a minute ago.
                s.pop("pw", None)
                sid = s["sid"]
            admin_db.run(inst.db, "UPDATE AdminSession SET until = until - 60 WHERE id_hash = ?", (admin.auth.session_hash(sid),))
            self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 200)
            # The first start writes the account anew: nothing to note. The same password at the next start keeps it.
            admin.core.save_settings(owner_password_at=None)
            admin_db.run(inst.db, "DELETE FROM ServerKey WHERE name = 'owner'")
            self.assertEqual(admin.auth.owner_file_at_start(), "written")
            self.assertFalse(admin.core.settings().get("owner_password_at"))
            self.assertEqual(admin.auth.owner_file_at_start(), "kept")
            self.assertFalse(admin.core.settings().get("owner_password_at"))
            self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 200)
            # A new one in .env at this start: the moment noted, and the older sign-in ends.
            with mock.patch.object(admin.core, "PASSWORD", self.NEW):
                self.assertEqual(admin.auth.owner_file_at_start(), "written")
                self.assertTrue(admin.core.settings().get("owner_password_at"))
                self.assertEqual(inst.client.get("/opendmtq/admin/").status_code, 302)

    def test_in_containers_the_command_line_does_it(self):
        with Install() as inst:
            server_with_data(inst.root)
            with admin.app.test_request_context():
                _, token = admin.tokens.make("owners", "write", ("admin", True, None))
            r = inst.client.post("/opendmtq/api/v1/server/password", json={"password": self.NEW}, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "by_command"))
            self.assertIn("./opendmtq password", r.get_json()["error"]["message"])
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("./opendmtq password", page)
            self.assertNotIn('action="/opendmtq/admin/server/password"', page)
        # Kubernetes: the Secret the chart named, and the restart that takes it.
        with Install() as inst, mock.patch.object(admin.setup, "IN_KUBERNETES", True), \
                mock.patch.dict(os.environ, {"OPENDMTQ_RELEASE": "home", "POD_NAMESPACE": "games", "OPENDMTQ_ADMIN_SECRET": "home-opendmtq-admin"}):
            inst.sign_in()
            page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
            self.assertIn("kubectl -n games create secret generic home-opendmtq-admin --from-literal=ADMIN_PASSWORD=&lt;password&gt;", page)
            self.assertIn("kubectl -n games rollout restart deploy -l app.kubernetes.io/instance=home", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DeletePartCommandTest(unittest.TestCase):
    """ADM-166: a part of the data these pages cannot delete names the command that does on the server PC, the install's
    own with the part's name (it named Docker Compose's for the game files on every install, whatever the part)."""

    def test_each_install_names_its_own_command_and_the_part(self):
        for kind, want in (("docker", "./opendmtq delete-data recordings"), ("windows", "OpenDMTQ.exe delete-data recordings"),
                           ("host", "opendmtq delete-data recordings")):
            with mock.patch.object(admin.lifecycle, "install_kind", lambda kind=kind: kind):
                self.assertEqual(admin.lifecycle.delete_part_command("recordings"), want, kind)
        # Kubernetes deletes the data's volumes whole: its command for every part.
        with mock.patch.object(admin.lifecycle, "install_kind", lambda: "kubernetes"):
            self.assertIn("delete pvc", admin.lifecycle.delete_part_command("game"))

    def test_the_page_and_the_api_say_it_for_that_part_alone(self):
        with Install() as inst, mock.patch.object(admin.lifecycle, "install_kind", lambda: "host"):
            sizes = {part: {"bytes": 1, "can_delete": part != "logs"} for part in server_data.PARTS}
            with mock.patch.object(server_data, "sizes", lambda layout: sizes):
                parts = {p["part"]: p for p in admin.lifecycle.data_parts()}
                self.assertEqual(parts["logs"]["command"], "opendmtq delete-data logs")
                self.assertTrue(all(p["command"] == "" for name, p in parts.items() if name != "logs"))
                inst.sign_in()
                page = inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
                self.assertIn("<code>opendmtq delete-data logs</code>", page)
                self.assertNotIn("./opendmtq delete-data game", page)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class DeleteAndRepairTest(unittest.TestCase):
    """Deleting the data and the repair from the page and the API, as jobs (ADM-110, ADM-112, API-45, API-46)."""

    def setUp(self):
        self.inst = Install().__enter__()
        server_with_data(self.inst.root)
        # The admin pages' paths onto this test's data (Install's own patch covers the database, the apps and backups).
        self.extra = mock.patch.dict(os.environ, {"OPENDMTQ_DB": self.inst.path("state/dmtq.db3"), "OPENDMTQ_APK": self.inst.path("apk"),
                                                  "OPENDMTQ_BACKUPS": self.inst.path("backups"),
                                                  "OPENDMTQ_CUSTOM": self.inst.path("custom"),
                                                  "OPENDMTQ_LOGS": self.inst.path("state/logs"),
                                                  "OPENDMTQ_CONTENT": self.inst.path("content")})
        self.extra.start()
        self.inst.sign_in()
        with self.inst.client.session_transaction("/opendmtq/admin/") as s:
            self.csrf = s["csrf"]

    def tearDown(self):
        self.extra.stop()
        self.inst.__exit__(None, None, None)
        # The jobs are the service's, kept in memory: the other tests start with none.
        for job in list(admin.jobs._jobs.values()):
            job["ended"].wait(30)
        admin.jobs._jobs.clear()

    def wait(self, job_id):
        job = admin.jobs._jobs[job_id]
        self.assertTrue(job["ended"].wait(30))
        return job

    def test_the_page_lists_each_part_with_its_size(self):
        page = self.inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
        for part in server_data.PARTS:
            self.assertIn(f'value="{part}"', page)
        self.assertIn("4.9 KB", page)

    def test_without_the_word_nothing_goes(self):
        r = self.inst.client.post("/opendmtq/admin/server/data", data={"csrf": self.csrf, "part": "apps", "backup": "yes"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(os.path.exists(self.inst.path("apk/out/OpenDMTQ-x.apk")))

    def test_a_backup_first_then_the_parts_ticked(self):
        r = self.inst.client.post("/opendmtq/admin/server/data", data={"csrf": self.csrf, "part": ["database", "backups"],
                                                                     "backup": "yes", "confirm": "delete"})
        self.assertEqual(r.status_code, 302)
        backups = os.listdir(self.inst.path("backups"))
        # The backup made first stays; the two before it went.
        self.assertEqual(len(backups), 1)
        self.assertIn("before-delete", backups[0])
        con = sqlite3.connect(self.inst.path("state/dmtq.db3"))
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM Member").fetchone()[0], 0)
        finally:
            con.close()
        self.assertIn("server:delete-data", [c["what"] for c in admin_db.changes(self.inst.db)])

    def test_a_new_season_by_its_name(self):
        con = sqlite3.connect(self.inst.path("state/dmtq.db3"))
        try:
            players = con.execute("SELECT COUNT(*) FROM Member WHERE udid IS NOT ?", (admin.core.CHECK_UDID,)).fetchone()[0]
            con.execute("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, changed_at, changed_by) VALUES ('song', 1, 'any', '[]', 0, 1, ''), ('song', 2, 'any', '[]', 0, 1, '')")
            con.execute("INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by) VALUES (10, 300, 1, '')")
            con.commit()
        finally:
            con.close()
        self.inst.client.set_cookie("opendmtq_lang", "en")
        page = self.inst.client.get("/opendmtq/admin/server").get_data(as_text=True)
        # It stands apart from the list to tick, and its question says who goes.
        season = page[page.index('id="season"'):page.index('class="table-scroll"', page.index('id="season"'))]
        self.assertIn('name="part" value="database"', season)
        self.assertNotIn('id="part-database"', page)
        self.assertRegex(season, f"Start a new season\\? {players} players? and [\\d,]+ plays? go\\.")
        self.inst.client.post("/opendmtq/admin/server/data", data={"csrf": self.csrf, "part": "database", "backup": "yes", "confirm": "New  season"})
        job = self.wait(list(admin.jobs._jobs)[-1])
        self.assertEqual([words for _, words in job["said"]][1:], ["The new season has begun.", "Still here: 2 locks, 1 chart price."])

    def test_the_api_deletes_with_the_word_and_counts_the_parts(self):
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "write", ("admin", True, None))
        headers = {"Authorization": f"Bearer {token}"}
        listed = self.inst.client.get("/opendmtq/api/v1/server/data", headers=headers).get_json()
        self.assertEqual([p["part"] for p in listed["items"]], list(server_data.PARTS))
        refused = self.inst.client.post("/opendmtq/api/v1/server/data/delete", json={"parts": ["apps"], "confirm": "no"}, headers=headers)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.get_json()["error"]["code"], "not_confirmed")
        answer = self.inst.client.post("/opendmtq/api/v1/server/data/delete", json={"parts": ["apps"], "backup": False, "confirm": "delete"},
                                       headers=headers)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(self.wait(answer.get_json()["job"]["id"])["state"], "done")
        self.assertEqual(os.listdir(self.inst.path("apk/out")), [])
        state = self.inst.client.get("/opendmtq/api/v1/server", headers=headers).get_json()
        self.assertEqual(state["install"], "docker")
        self.assertFalse(state["runs_itself"])
        self.assertEqual(state["commands"]["uninstall"], "./opendmtq uninstall")
        self.assertEqual(self.inst.client.post("/opendmtq/api/v1/server/uninstall", json={"confirm": "uninstall"}, headers=headers).status_code, 404)

    def test_neither_runs_beside_a_restore(self):
        # A restore holds backups._restoring as long as it runs: the deletion and the repair are refused meanwhile (both
        # went ahead before), and while a repair runs a restore and a backup wait for it.
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "write", ("admin", True, None))
        headers = {"Authorization": f"Bearer {token}"}
        self.assertTrue(admin.backups._restoring.acquire(blocking=False))
        try:
            for path, body in (("/server/data/delete", {"parts": ["apps"], "backup": False, "confirm": "delete"}),
                               ("/server/repair", None)):
                r = self.inst.client.post("/opendmtq/api/v1" + path, json=body, headers=headers)
                self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "busy"), path)
            self.assertTrue(os.listdir(self.inst.path("apk/out")))
        finally:
            admin.backups._restoring.release()
        # A repair held mid-way: a restore and a backup made now are refused until it ends.
        going, go_on = threading.Event(), threading.Event()
        real_run = admin.lifecycle.repairing.run

        def slow_run(*args, **kw):
            going.set()
            go_on.wait(20)
            return real_run(*args, **kw)
        with mock.patch.object(admin.lifecycle.repairing, "run", slow_run):
            r = self.inst.client.post("/opendmtq/api/v1/server/repair", headers=headers)
            self.assertEqual(r.status_code, 202)
            self.assertTrue(going.wait(20))
            backup = sorted(os.listdir(self.inst.path("backups")))[0]
            with admin.app.test_request_context():
                with self.assertRaises(admin.core.Refused) as refused:
                    admin.backups.start_restore(backup)
                self.assertEqual(refused.exception.code, "busy")
                with self.assertRaises(admin.core.Refused):
                    admin.backups.create()
            go_on.set()
            self.wait(r.get_json()["job"]["id"])
        # Ended: the lock is free again.
        self.assertTrue(admin.backups._restoring.acquire(blocking=False))
        admin.backups._restoring.release()

    def test_the_repair_makes_folders_and_the_owner_sign_in_again(self):
        import shutil
        shutil.rmtree(self.inst.path("backups"))
        os.makedirs(self.inst.path("backups"))
        shutil.rmtree(self.inst.path("state/live-rec"))
        with mock.patch.object(admin.apps, "start_build", return_value=("job1", "192.168.0.10")) as build:
            r = self.inst.client.post("/opendmtq/admin/server/repair", data={"csrf": self.csrf})
            self.assertEqual(r.status_code, 302)
            job = max(admin.jobs.listing(), key=lambda j: j["started"])
            self.wait(job["id"])
        said = " ".join(words for _, words in job["said"])
        self.assertIn("made again", said)
        self.assertTrue(os.path.isdir(self.inst.path("state/live-rec")))
        # The owner's sign-in to the site in the server's database (ServerKey owner, owner.pass until 0.12.0).
        self.assertEqual(json.loads(admin_db.secret(self.inst.db, "owner"))["name"], "admin")
        # latest.json names no app: built again, as the App page builds it.
        build.assert_called_once()

    def test_the_repair_says_a_missing_database_with_the_backup_that_holds_it(self):
        # The database gone while the server runs, its backups beside it: Check and repair says so with the newest backup,
        # and leaves no empty database in its place (ADM-521; before, it said "Database: none yet. The server makes it at
        # its start.").
        name = admin.backups.make_backup("manual")
        os.remove(self.inst.path("state/dmtq.db3"))
        with mock.patch.object(admin.apps, "start_build", return_value=("job1", "192.168.0.10")):
            r = self.inst.client.post("/opendmtq/admin/server/repair", data={"csrf": self.csrf})
            self.assertEqual(r.status_code, 302)
            job = max(admin.jobs.listing(), key=lambda j: j["started"])
            self.wait(job["id"])
        said = {words: tone for tone, words in job["said"]}
        missing = next((w for w in said if "Database: missing." in w), None)
        self.assertIsNotNone(missing, said)
        self.assertIn(f"<code>{name}</code>", missing)
        self.assertIn("restore it on the Backups page", missing)
        self.assertEqual(said[missing], "bad")
        self.assertFalse(os.path.exists(self.inst.path("state/dmtq.db3")))

    def test_a_backup_restores_into_a_missing_databases_place(self):
        # That backup's Restore puts it back, with nothing of now to save first (ADM-521; before, it refused: "the current
        # state could not be saved first").
        name = admin.backups.make_backup("manual")
        os.remove(self.inst.path("state/dmtq.db3"))
        before = sorted(os.listdir(self.inst.path("backups")))
        with mock.patch.object(admin.songs, "rebuild"):
            self.inst.client.post(f"/opendmtq/admin/backups/{name}", data={"csrf": self.csrf, "action": "restore"})
        job = max(admin.jobs.listing(), key=lambda j: j["started"])
        self.wait(job["id"])
        self.assertIn("The server had no database: it now holds that backup's data.",
                      " ".join(str(words) for _, words in job["said"]))
        con = sqlite3.connect(self.inst.path("state/dmtq.db3"))
        try:
            self.assertEqual(sorted(r[0] for r in con.execute("SELECT nickname FROM Member")), ["one", "two"])
        finally:
            con.close()
        # Nothing of now to save: no backup made before it.
        self.assertEqual(sorted(os.listdir(self.inst.path("backups"))), before)

    def lost(self, backup):
        """The note a start leaves beside the database when it found the file gone (status.LOST_NOTE), naming backup."""
        with open(self.inst.path("state/database-lost.json"), "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time()), "backup": backup}, f)

    def test_a_lost_database_is_said_on_status_until_a_backup_is_restored(self):
        # After a start found the database gone, the Status page read as a new server's ("Next step: Players") and nothing
        # said the data was gone or that a backup held it: now its first line says so and names that backup by its age,
        # with the page's one main button to the Backups page, the setup's line behind it; a restore ends it (ADM-552).
        from tests.test_setup import main_buttons
        # The newest backup nine days old: the old backup's line, which leads to the Backups page too, stays plain.
        name = admin.backups.make_backup("auto")
        nine_days = time.time() - 9 * 86400 - 60
        os.utime(self.inst.path(f"backups/{name}"), (nine_days, nine_days))
        for other in os.listdir(self.inst.path("backups")):
            os.utime(self.inst.path(f"backups/{other}"), (nine_days - 60, nine_days - 60)) if other != name else None
        self.lost(name)
        for lang, words, go in (
                ("en", "The server's database was gone when it last started, so it started with an empty one. The newest "
                       "backup (9 d ago) holds the data from before.", "Restore from a backup"),
                ("ko", "서버가 마지막으로 시작할 때 데이터베이스가 없어 빈 데이터베이스로 시작했습니다. 이전 데이터는 가장 최근 "
                       "백업(9일 전)에 있습니다.", "백업에서 복원")):
            self.inst.client.set_cookie("opendmtq_lang", lang, path="/")
            page = self.inst.client.get("/opendmtq/admin/").get_data(as_text=True)
            self.assertIn(f'<div class="alert bad"><i></i><span>{html.escape(words, quote=False)}</span>', page.replace("&#39;", "'"))
            self.assertEqual(main_buttons(page), [("a", go)], lang)
            self.assertIn(f'<a class="btn btn-sm btn-primary" href="/opendmtq/admin/backups">{go}</a>', page)
            self.assertNotIn("not set up yet", page)
            self.assertNotIn("설정이 아직 끝나지 않았습니다", page)
        # The API says it too, as the first thing to look at.
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "read", ("admin", True, None))
        facts = self.inst.client.get("/opendmtq/api/v1/status", headers={"Authorization": f"Bearer {token}"}).get_json()
        self.assertEqual(facts["attention"][0]["level"], "bad")
        self.assertIn("was gone when it last started", facts["attention"][0]["text"])
        # No backup of this server here: said so.
        self.lost("")
        self.inst.client.set_cookie("opendmtq_lang", "en", path="/")
        page = self.inst.client.get("/opendmtq/admin/").get_data(as_text=True)
        self.assertIn("No backup of this server is here to bring the data back.", page)

    def test_a_lost_database_no_backup_brings_back_is_taken_as_it_is(self):
        # ADM-563: with no backup of this server's here (none at that start, or deleted since), the line says so and
        # offers no restore: the server is a new one now, whose setup's line leads on with the page's one main button,
        # and the loss is taken as it is with one press, on the page and by the API. Before: "Restore from a backup" was
        # the page's main button, to a Backups page with none of this server's, the setup's line hidden, and the line
        # stayed until a restore or the database deleted on purpose.
        from tests.test_setup import main_buttons
        # The database is a new one: its players' step not done.
        steps = {"files": True, "address": True, "players": False, "app": True}
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "write", ("admin", True, None))
        bearer = {"Authorization": f"Bearer {token}"}
        for named in ("", "opendmtq-server-backup-20261201-000000-auto.tar.gz"):
            self.lost(named)
            for lang, said, go, ok_words, restore in (
                    ("en", "No backup of this server is here to bring the data back.", "Continue the setup",
                     "Go on with the new database", "Restore from a backup"),
                    ("ko", "데이터를 되돌릴 이 서버의 백업이 없습니다.", "설정 계속하기", "새 데이터베이스로 계속하기",
                     "백업에서 복원")):
                self.inst.client.set_cookie("opendmtq_lang", lang, path="/")
                with mock.patch.object(admin.setup, "steps_done", lambda: dict(steps)):
                    page = self.inst.client.get("/opendmtq/admin/").get_data(as_text=True)
                self.assertIn(said, page)
                self.assertNotIn(restore, page)
                self.assertEqual(main_buttons(page), [("a", go)], (named, lang))
                self.assertIn(f'<form method="post" action="/opendmtq/admin/status/database-lost"><input type="hidden" '
                              f'name="csrf" value="{self.csrf}"><button class="btn btn-sm">{ok_words}</button></form>', page)
            facts = self.inst.client.get("/opendmtq/api/v1/status", headers=bearer).get_json()
            self.assertEqual((facts["attention"][0]["level"], facts["attention"][0]["link"]), ("bad", "lost-ok"))
        # Taken as it is on the page: the line gone, said once.
        self.inst.client.set_cookie("opendmtq_lang", "en", path="/")
        r = self.inst.client.post("/opendmtq/admin/status/database-lost", data={"csrf": self.csrf})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(os.path.exists(self.inst.path("state/database-lost.json")))
        page = self.inst.client.get("/opendmtq/admin/").get_data(as_text=True)
        self.assertIn("The server goes on with the new database.", page)
        self.assertNotIn("was gone when it last started", page)
        # And by the API: 404 with none, the note gone with one.
        r = self.inst.client.delete("/opendmtq/api/v1/status/database-lost", headers=bearer)
        self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (404, "not_lost"))
        self.lost("")
        r = self.inst.client.delete("/opendmtq/api/v1/status/database-lost", headers=bearer)
        self.assertEqual((r.status_code, r.get_json()), (200, {"deleted": "database-lost"}))
        self.assertFalse(os.path.exists(self.inst.path("state/database-lost.json")))

    def test_a_database_server_that_does_not_answer_is_said_as_that(self):
        # ADM-571: the server's data on a database server that does not answer: a page, the Status page and the API say why
        # and what changes how it is reached, its new address by the command (before: "the game database is missing or
        # damaged. If damaged, restore a backup", and only the Server page's tile said that nothing answers).
        url = {"DATABASE_URL": "mariadb://opendmtq@127.0.0.1:9/opendmtq", "DATABASE_PASSWORD": "x"}
        with admin.app.test_request_context():
            _, token = admin.tokens.make("test", "read", ("admin", True, None))
        with mock.patch.dict(os.environ, url), mock.patch.object(admin.core, "_pools", {}):
            for lang, said, how in (
                    ("en", "The database cannot be used: nothing answers at 127.0.0.1:9.",
                     "a new address of its server: <code>./opendmtq db set &lt;address&gt; --new-address</code>"),
                    ("ko", "데이터베이스를 쓸 수 없습니다: 127.0.0.1:9에서 응답하는 곳이 없습니다.",
                     "주소가 바뀌었다면: <code>./opendmtq db set &lt;주소&gt; --new-address</code>")):
                with admin.app.test_request_context(headers={"Cookie": f"opendmtq_lang={lang}"}):
                    words = str(admin.core.database_words())
                self.assertTrue(words.startswith(said), words)
                self.assertIn(how, words)
                self.assertNotIn("damaged", words)
            r = self.inst.client.get("/opendmtq/api/v1/players", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (503, "database_unavailable"))
            self.assertIn("nothing answers at 127.0.0.1:9", r.get_json()["error"]["message"])
        # SQLite's file: missing or damaged, as before.
        with admin.app.test_request_context():
            self.assertIn("missing or damaged", str(admin.core.database_words()))

    def test_a_silent_database_server_is_waited_for_once(self):
        # ADM-572: a database server that leaves a connection without an answer: the page's next ones fail at once for a few
        # seconds (before: each waited its five seconds out: 25 s for Status, 47 s for an API call); one that refuses is
        # asked each time, and one that answers again is used.
        from opendmtq_tools.data import db as dbm
        tries = []

        class Answer:
            pass

        def connect(*a, **k):
            tries.append(1)
            if len(tries) == 1:
                clock[0] += 5
                raise dbm.DbError("timed out", why="timeout")
            if len(tries) == 2:
                raise dbm.DbError("refused", why="refused")
            return Answer()

        clock = [100.0]
        pool = dbm.Pool(mock.Mock(dialect="pgsql", connect_timeout=5))
        with mock.patch.object(dbm.Database, "connect", connect), mock.patch.object(dbm.time, "monotonic", lambda: clock[0]):
            for _ in range(3):
                with self.assertRaises(dbm.DbError) as e:
                    pool.get()
                self.assertEqual(e.exception.why, "timeout")
            self.assertEqual(len(tries), 1)
            clock[0] += dbm.SILENT
            with self.assertRaises(dbm.DbError) as e:
                pool.get()
            self.assertEqual((e.exception.why, len(tries)), ("refused", 2))
            self.assertIsInstance(pool.get(), Answer)

    def test_a_restore_or_the_database_emptied_on_purpose_ends_the_lost_line(self):
        # The line stays until the data is back or the owner starts afresh: a backup's Restore, or Delete the database on
        # the Server page, removes the start's note (ADM-553).
        name = admin.backups.make_backup("auto")
        self.lost(name)
        # That backup's Restore puts the data back: the line goes, the setup's way back where it is not done.
        with mock.patch.object(admin.songs, "rebuild"):
            self.inst.client.post(f"/opendmtq/admin/backups/{name}", data={"csrf": self.csrf, "action": "restore"})
        self.wait(max(admin.jobs.listing(), key=lambda j: j["started"])["id"])
        self.assertFalse(os.path.exists(self.inst.path("state/database-lost.json")))
        self.inst.client.set_cookie("opendmtq_lang", "en", path="/")
        page = self.inst.client.get("/opendmtq/admin/").get_data(as_text=True)
        self.assertNotIn("was gone when it last started", page)
        # The database emptied on purpose ends it too.
        self.lost(name)
        self.inst.client.post("/opendmtq/admin/server/data", data={"csrf": self.csrf, "part": ["database"], "confirm": "delete"})
        self.wait(max(admin.jobs.listing(), key=lambda j: j["started"])["id"])
        self.assertFalse(os.path.exists(self.inst.path("state/database-lost.json")))


if __name__ == "__main__":
    unittest.main()
