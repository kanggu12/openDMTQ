"""Backups, restores and moves through the data layer (opendmtq_tools/data/move.py): the canonical dump, snapshots from
SQLite and from a network database, a move there and back with identical dumps, the move's checks of the source and the
target, the identities after a load, and the restore's keep rules on SQLite and, in one transaction, on a network
database while a phone writes."""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools import shared
from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import move
from opendmtq_tools.data import settings as st
from opendmtq_tools.signin import presets, providers
from opendmtq_tools.signin import secrets as sealing

from .test_data_common import FreshDatabases, backend_settings, make_schema, schema_or_skip, sqlite_settings


def dump_text(d):
    """A database's canonical dump as text."""
    out = io.StringIO()
    move.dump(d, out)
    return out.getvalue()


def put_provider(d, provider_id, name, secret="v1:a-made-up-sealed-secret", off=0, key="", position=1, **settings):
    """A sign-in provider's row as the pages keep one: a directory where its settings have addresses."""
    kind, kept = ("ldap", "bind_password") if "urls" in settings else ("oidc", "client_secret")
    d.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
              "made_at, changed_at, callback) VALUES (?, ?, ?, ?, ?, '[\"site\"]', ?, ?, 1, '{}', 1, 1, ?)",
              (provider_id, kind, name, position, off, json.dumps(settings),
               json.dumps({kept: secret}, separators=(",", ":")), key))


def seed(d, plays=60, start=1700000000):
    """Made-up data with the values a move must keep exactly: Korean and trailing-space names, a second phone's row with
    no id, a NULL score and the 32-bit cap, reals, case-free names that MySQL's own order puts otherwise (a_b, a-b), a
    webhook, sign-ins, the server's own state."""
    rows = [(i, f"player {i}", str(i), str(i), f"phone {i}", f"c{i}") for i in range(1, 21)]
    rows += [(9001, "김하늘", "9001", "9001", "k", "c9001"), (9002, "Zoë ", "9002", "9002", "t", "c9002"),
             (None, "second phone", "9001", "9003", "n", None)]
    d.executemany("INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES (?, ?, ?, ?, ?, ?)", rows)
    d.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  [(1 + i % 20, i % 7, (i * 7919) % 1000001, "SABCD"[i % 5], i % 1001, i % 2, start + i, i % 2)
                   for i in range(plays)])
    d.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
              "VALUES (77, 9001, NULL, 'A', 'N', 'N', 900, 0), (78, 9001, 2147483647, 'S', 'Y', 'Y', 1000, 1)")
    d.executemany("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES (?, ?, ?, ?, ?, 0)",
                  [("Ann", "p1", "", 0, 1), ("bob", "p2", "n", 1, 2), ("a_b", "p3", "", 0, 3), ("a-b", "p4", "", 0, 4)])
    d.execute("INSERT INTO Webhook (url, kind, lang, events, made_by, made_at) VALUES (?, 'discord', 'en', '[]', 'Ann', 5)",
              ("https://chat.example/hooks/1",))
    d.execute("INSERT INTO WebhookMessage (hook, key, kind, event, made_at, next_at) VALUES (1, 'k1', 'discord', 'e', 6, ?)",
              (1700000000.123456789,))
    d.execute("INSERT INTO SignIn (access, puid, at, key, guid) VALUES ('a1', '1', 10, 'k', 1), ('a2', '2', 11, NULL, NULL)")
    d.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', ?, 1), ('db_id', ?, 2)",
              ('{"text": "hello"}', '"made-up-id"'))
    # A sign-in provider with its encrypted secret, the accounts of its people (one with a subject as long as they come), a
    # sign-in under way and the record of one.
    put_provider(d, "idp1", "사내 로그인")
    d.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES ('idp1', ?, 'Ann', 'ann@example.com', 3), "
              "('idp1', 'short', 'a_b', '', 4)", ("s" * 255,))
    d.execute("INSERT INTO SignInFlow (state_hash, provider, door, nonce, verifier, return_url, carry, expires) VALUES "
              "('f1', 'idp1', 'site', 'n', 'v', 'https://dmtq.example.com/opendmtq/sso/callback', '{}', 5)")
    d.execute("INSERT INTO SignInEvent (at, provider, door, who, account, outcome, why, address) VALUES "
              "(6, 'idp1', 'site', 'ann@example.com', 'Ann', 'ok', '', '192.168.1.20')")
    # What the owner has locked, asks for and sends, and what one player has of it: a quest whose number a later one took, its
    # last round open and the one before done, a mail in both languages that stays until it is taken back.
    d.execute("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, from_at, until_at, changed_at, changed_by) VALUES "
              "('song', 12, 'any', '[{\"type\":\"level\",\"value\":20}]', 1, NULL, 9, 1, 'Ann'), ('chart', 120, 'all', '[]', 0, 8, NULL, 1, '가')")
    d.execute("INSERT INTO PlayerOpen (guid, kind, target, state, how, at) VALUES (1, 'song', 12, 'open', 'max', 7), (1, 'chart', 120, 'told', 'rule', 7)")
    for number in (3, 7):
        d.execute("INSERT INTO Quest (id, place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, made_at, changed_at) VALUES "
                  "(?, 'weekly', 0, '', 1, ?, '[{\"what\":\"play\",\"count\":2}]', '[]', 'some', 0, '[1]', NULL, 1, 1)",
                  (number, '{"line": {"ko": "이번 주", "en": "This week"}}'))
    d.execute("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (1, 7, 2900, '[2]', 8, 8), (1, 7, 2901, '[1]', NULL, 9)")
    d.execute("INSERT INTO Mail (id, set_key, words, gift, who, since_guid, players, notice, show_at, until_at, made_at, made_by) VALUES "
              "(5, 'welcome', ?, 'null', 'all', 0, '[]', 1, 1, NULL, 1, 'Ann')", ('{"line": {"ko": "환영해요 ", "en": "Welcome"}}',))
    d.execute("INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (1, 5, 9, 'site')")


class Dumps(FreshDatabases):
    """DB-102: the canonical dump: the same data gives the same bytes whatever order it came in; BoardStamp as its sum;
    no process table and no derived column in it."""

    def test_same_data_same_bytes(self):
        a = self.lite
        seed(a)
        other = dbm.Database.connect(sqlite_settings(self.folder, "other.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(other.close)
        make_schema(other, self.schema)
        # The same rows, the case-free names and the webhooks in another order.
        seed(other)
        other.execute("DELETE FROM SiteUser")
        other.executemany("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES (?, ?, ?, ?, ?, 0)",
                          [("a-b", "p4", "", 0, 4), ("bob", "p2", "n", 1, 2), ("a_b", "p3", "", 0, 3), ("Ann", "p1", "", 0, 1)])
        other.execute("UPDATE BoardStamp SET n = ?", (a.value("SELECT n FROM BoardStamp"),))
        self.assertEqual(dump_text(other), dump_text(a))
        text = dump_text(a)
        self.assertIn('{"table": "BoardStamp", "sum": ', text)
        for name in ("OdqLock", "Lease", "Job"):
            self.assertNotIn(f'"table": "{name}"', text)
        self.assertNotIn("url_hash", text)
        self.assertIn('"김하늘"', text)

    def test_how_long_one_statement_is(self):
        # The INSERTs of a batch, by what each holds: as many rows as ever of short ones, long ones by their text, one that is too long alone.
        sent = []

        class Taken:
            q = staticmethod(lambda name: name)
            _raw = staticmethod(lambda statement, values: sent.append((statement.count("(%s, %s)"), len(values))))

        class Table:
            name = "T"

        def counts(*lengths):
            sent.clear()
            move.network_insert(Taken, Table, ["a", "b"], [(n, "x" * length) for n, length in enumerate(lengths)])
            self.assertTrue(all(values == 2 * rows for rows, values in sent))
            return [rows for rows, _ in sent]

        half = move.INSERT_TEXT // 2
        self.assertEqual(counts(*[10] * 1100), [500, 500, 100])
        self.assertEqual(counts(half, half, half, 1, 1), [2, 3])
        self.assertEqual(counts(1, 5 * half, 1, half), [1, 1, 2])
        self.assertEqual(counts(5 * half), [1])
        self.assertEqual(counts(), [])

    def test_a_dump_for_support_holds_no_secret(self):
        # DB-157: ./opendmtq db dump and GET /server/database/dump hold none of the server's secrets: its keys, the admin
        # pages' sessions, the one-time links and values shown once as each table's count and digest; a password's hash,
        # an API token's, a game sign-in's token and key, a webhook's address value by value by their digests, the same
        # value's the same digest on every database; a move's comparison still of the whole rows (before: every one of
        # them as it is, in a file offered for support).
        secrets = ("a-made-up-cookie-key-0123456789", "a-made-up-session-hash", "a-made-up-token-hash", "p1",
                   "a-made-up-access-hash", "a-made-up-sign-in-key", "https://chat.example/hooks/1", "a-made-up-link-token")
        # DB-190: nor a sign-in provider's secret, encrypted as it is; the provider itself is in it.
        sealed = "v1:a-made-up-sealed-secret"
        hidden_token = move.hidden(secrets[2])
        for d in self.dbs:
            seed(d)
            d.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('site_cookie', ?, 1)", (secrets[0],))
            d.execute("INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES (?, 'admin', 1, 2)", (secrets[1],))
            d.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES "
                      "('0123456789ab', 'script', 'write', ?, 'admin', 1, 1)", (secrets[2],))
            d.execute("INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (?, 'Ann', '/', 2)", (secrets[7],))
            d.execute("INSERT INTO SignIn (access, puid, at, key, guid) VALUES (?, '3', 12, ?, 3)", (secrets[4], secrets[5]))
            text = dump_text(d)
            for secret in secrets:
                self.assertNotIn(f'"{secret}"', text, (d.dialect, secret))
            self.assertNotIn(sealed, text, d.dialect)
            self.assertIn('"사내 로그인"', text)
            # Each secret by its digest, the same value's the same on every database (a dump for support still compares).
            self.assertIn(f'"{hidden_token}"', text)
            self.assertRegex(text, r'\{"table": "ServerKey", "columns": \[[^\]]*\], "rows": 1, "sha256": "[0-9a-f]{64}"\}')
            # The rest as it is: the players' names, the accounts' own.
            self.assertIn('"김하늘"', text)
            self.assertIn('"Ann"', text)
            # What a move compares: the rows whole, so that a copy that lost a key's value is no copy.
            before = move.digests(d)[0]["ServerKey"]
            d.execute("UPDATE ServerKey SET secret = 'another' WHERE name = 'site_cookie'")
            self.assertNotEqual(move.digests(d)[0]["ServerKey"], before, d.dialect)


class Snapshots(FreshDatabases):
    """DB-103, DB-104: a backup's snapshot: from SQLite the online backup without the rows of the tables a backup leaves
    out (their bytes gone from the file), every table with whole; from a network database one consistent read into a
    SQLite file with the indexes, the triggers and BoardStamp's one row as the sum."""

    def test_from_sqlite(self):
        seed(self.lite)
        secret = "a-made-up-cookie-key-0123456789"
        self.lite.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('site_cookie', ?, 1)", (secret,))
        path = os.path.join(self.folder, "snap.db3")
        counts = move.snapshot(self.lite, path)
        self.assertEqual(counts["Member"], 23)
        with open(path, "rb") as f:
            self.assertNotIn(secret.encode(), f.read())
        # Closed, not only committed (sqlite3's with): Windows removes no file a connection holds open.
        with contextlib.closing(sqlite3.connect(path)) as s:
            self.assertEqual(s.execute("SELECT COUNT(*) FROM ServerKey").fetchone()[0], 0)
            self.assertEqual(s.execute("SELECT COUNT(*) FROM PlayLog").fetchone()[0], 60)
        move.snapshot(self.lite, path, whole=True)
        with contextlib.closing(sqlite3.connect(path)) as s:
            self.assertEqual(s.execute("SELECT secret FROM ServerKey").fetchone()[0], secret)

    def test_from_a_network_database(self):
        if self.net is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        seed(self.net, plays=move.READ_BATCH + 7)
        path = os.path.join(self.folder, "net.db3")
        counts = move.snapshot(self.net, path, whole=True)
        self.assertEqual(counts["PlayLog"], move.READ_BATCH + 7)
        snap = dbm.Database.connect(sqlite_settings(self.folder, "net.db3"), "test", schema=self.schema)
        self.addCleanup(snap.close)
        self.assertEqual(dump_text(snap), dump_text(self.net))
        self.assertEqual(snap.value("SELECT COUNT(*) FROM BoardStamp"), 1)
        names = {r[0] for r in snap.raw.execute("SELECT name FROM sqlite_master WHERE type IN ('index', 'trigger')")}
        self.assertIn("PlayLog_board", names)
        self.assertIn("PlayLog_stamp_insert", names)
        self.assertEqual(snap.raw.execute("PRAGMA integrity_check").fetchone()[0], "ok")


class Moves(FreshDatabases):
    """DB-105, DB-106: a move to the network database and back to SQLite, the dumps identical at each step; a
    difference named by its table; the next ids past the copied ones."""

    network = True

    def test_the_sign_in_providers_go_with_a_move(self):
        # DB-187: a move carries the providers whole: the rows with their encrypted secrets and the key that opens them, whose
        # person each account is, a sign-in under way and the record, the same on the database it goes to.
        seed(self.lite, plays=1)
        self.lite.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('secrets', ?, 1)", ("ab" * 32,))
        move.copy(self.lite, self.net, work=self.folder)
        for table in ("IdentityProvider", "IdentityLink", "SignInFlow", "SignInEvent", "ServerKey"):
            rows = [sorted(map(tuple, d.rows(f"SELECT * FROM {d.q(table)}"))) for d in (self.lite, self.net)]
            self.assertTrue(rows[0], table)
            self.assertEqual(rows[1], rows[0], table)
        # The record's next line gets an id past the copied one's.
        self.net.execute("INSERT INTO SignInEvent (at, provider, door, outcome) VALUES (7, 'idp1', 'site', 'ok')")
        self.assertEqual(self.net.value("SELECT COUNT(*) FROM SignInEvent"), 2)

    def test_there_and_back(self):
        seed(self.lite, plays=move.READ_BATCH * 2 + 3)
        before = dump_text(self.lite)
        counts = move.copy(self.lite, self.net, work=self.folder)
        self.assertEqual(counts["PlayLog"], move.READ_BATCH * 2 + 3)
        self.assertEqual(dump_text(self.net), before)
        back = os.path.join(self.folder, "back.db3")
        move.snapshot(self.net, back, whole=True)
        home = dbm.Database.connect(sqlite_settings(self.folder, "back.db3"), "test", schema=self.schema)
        self.addCleanup(home.close)
        self.assertEqual(dump_text(home), before)
        # New rows after the copy get ids past the copied ones, on the network database as on SQLite.
        # (Past them, not always right after: MySQL's AUTO_INCREMENT keeps its highest mark of earlier rows.)
        top = self.net.value("SELECT MAX(id) FROM PlayLog")
        self.net.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                         "(1, 1, 1, 'A', 1, 0, 1)")
        self.assertGreater(self.net.insert_id(), top)
        self.assertEqual(self.net.value("SELECT MAX(id) FROM PlayLog"), self.net.insert_id())
        # A new quest and a new mail too: a player's rows of the ones before never become theirs.
        for table, values in (("Quest (place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, made_at, changed_at)", "('game', 0, '', 1, '{}', '[]', '[]', 'all', 0, '[]', 1, 1)"),
                              ("Mail (set_key, words, gift, who, since_guid, players, notice, show_at, made_at, made_by)", "('', '{}', 'null', 'all', 0, '[]', 0, 1, 1, '')")):
            name = table.split(" ", 1)[0]
            top = self.net.value(f"SELECT MAX(id) FROM {name}")
            self.net.execute(f"INSERT INTO {table} VALUES {values}")
            self.assertGreater(self.net.insert_id(), top, name)
        rowid = self.net.q("rowid")
        copied = self.net.value(f"SELECT MAX({rowid}) FROM Member")
        self.assertEqual(copied, self.lite.value("SELECT MAX(rowid) FROM Member"))
        self.net.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (77, 'new', '77', '77', 'x')")
        self.assertGreater(self.net.value(f"SELECT MAX({rowid}) FROM Member"), copied)

    def test_more_pictures_than_one_statement_takes(self):
        # A server with forty-five mails with a picture, 24 MB in all: more than MariaDB takes in one statement as it comes (16 MB).
        picture = "Zm9ydHk=" * 67500
        self.lite.executemany("INSERT INTO MailPicture (mail_id, type, width, height, digest, data) VALUES (?, 'image/webp', 1200, 800, ?, ?)",
                              [(n, f"{n:016x}", f"{n:08d}" + picture) for n in range(1, 46)])
        self.assertEqual(move.copy(self.lite, self.net, work=self.folder)["MailPicture"], 45)
        self.assertEqual(dump_text(self.net), dump_text(self.lite))

    def test_the_tables_that_changed_copied_again_alone(self):
        # DB-175: a move's copy again under its hold: the tables that changed alone, snapshotted and loaded without the
        # target's guards (the hold keeps the source's; nothing else writes to the target), committed, the two the same
        # by those tables' dumps and by the whole dump; a load that fails puts nothing in.
        seed(self.lite, plays=12)
        move.copy(self.lite, self.net, work=self.folder)
        self.lite.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (501, 'late', '501', '501', 'z')")
        # What changed: the players' table and the rankings' change number that follows it, nothing else.
        ours, theirs = move.digests(self.lite)[0], move.digests(self.net)[0]
        late = sorted(n for n in set(ours) | set(theirs) if n and ours.get(n) != theirs.get(n))
        self.assertEqual(late, ["BoardStamp", "Member"])
        again = os.path.join(self.folder, "again.db3")
        counts = move.snapshot(self.lite, again, whole=True, tables=late)
        self.assertEqual(sorted(counts), late)
        self.assertEqual(move.load(self.net, again, whole=True, tables=late, guarded=False)["Member"], 24)
        move.compare(self.lite, self.net, tables=late)
        move.compare(self.lite, self.net)
        # Committed: another connection sees it.
        other = self.connect()
        self.assertEqual(other.value("SELECT nickname FROM Member WHERE id = 501"), "late")
        # A load that fails (a table the snapshot does not hold: one of the network database's own of its players alone)
        # rolls back, the target as it was.
        partial = os.path.join(self.folder, "partial.db3")
        move.snapshot(self.net, partial, whole=True, tables=["Member"])
        self.net.execute("UPDATE Member SET nickname = 'changed after' WHERE id = 501")
        with self.assertRaises(move.MoveError):
            move.load(self.net, partial, whole=True, tables=["Member", "PlayLog"], guarded=False)
        self.assertEqual(other.value("SELECT nickname FROM Member WHERE id = 501"), "changed after")
        self.assertEqual(other.value("SELECT COUNT(*) FROM PlayLog"), 12)
        # The same from a network database, whose snapshot of some tables alone holds those tables and no schema of its
        # own: their dumps compare (the dump's first line, the whole database's, left out).
        self.net.execute("UPDATE Member SET nickname = 'late again' WHERE id = 501")
        snap_path = os.path.join(self.folder, "from-net.db3")
        move.snapshot(self.net, snap_path, whole=True, tables=late)
        snap = dbm.Database.connect(sqlite_settings(self.folder, "from-net.db3"), "test", schema=self.schema)
        self.addCleanup(snap.close)
        move.compare(snap, self.net, tables=late)
        self.assertEqual(move.digests(snap, late)[0], move.digests(self.net, late)[0])
        self.assertNotIn("", move.digests(snap, late)[0])

    def test_a_difference_is_named(self):
        seed(self.lite)
        move.copy(self.lite, self.net, work=self.folder)
        self.net.execute("UPDATE Play SET judgement = 999 WHERE pattern_id = 78")
        with self.assertRaises(move.MoveError) as caught:
            move.compare(self.lite, self.net)
        self.assertEqual((caught.exception.why, caught.exception.table), ("differ", "Play"))


class Checks(FreshDatabases):
    """DB-107, DB-108: the source's values the target would refuse; whether the target can take the data."""

    def test_source(self):
        self.lite.execute("INSERT INTO SignIn (access, puid, at) VALUES (?, 'p', 1)", ("x" * 70,))
        self.lite.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) "
                          "VALUES (1, 1, 'lots', 'A', 1, 0, 1)")
        self.lite.raw.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (5, CAST(X'4142FF43' AS TEXT), '5', '5', 'x')")
        report = move.check_source(self.lite, "mysql")
        self.assertEqual([(t, c) for t, c, _, _ in report["too_long"]], [("SignIn", "access")])
        self.assertEqual([(t, c) for t, c, _, _ in report["bad_value"]], [("PlayLog", "score")])
        self.assertEqual(report["not_utf8"], 1)
        self.assertEqual(move.check_source(self.lite, "sqlite")["too_long"], [])

    def test_target(self):
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        report = move.check_target(s)
        self.assertTrue(report["ok"], report)
        self.assertEqual((report["schema_version"], report["has_data"]), (self.schema.version, False))
        seed(self.net)
        self.assertTrue(move.check_target(s)["has_data"])
        self.net.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, 'later', 1, 'x')",
                         (self.schema.version + 1,))
        self.assertEqual(move.check_target(s)["why"], "newer")
        self.net.execute("DELETE FROM OdqSchema WHERE version > ?", (self.schema.version,))
        self.net._raw("CREATE TABLE odq_someone_elses (x BIGINT)")
        try:
            report = move.check_target(s)
            self.assertEqual((report["why"], report["detail"]), ("other_data", "odq_someone_elses"))
        finally:
            self.net._raw("DROP TABLE odq_someone_elses")
        wrong = st.DbSettings(s.dialect, host=s.host, port=s.port, name=s.name, user=s.user, password=s.password + "x")
        # The password, or a client certificate where a MySQL or MariaDB server offers TLS (DB-153).
        self.assertIn(move.check_target(wrong)["why"], ("login", "login_cert"))
        self.assertTrue(move.check_target(sqlite_settings(self.folder, "new.db3"))["ok"])

    def test_whose_data_is_there_and_a_server_that_runs_on_it(self):
        # DB-156: what a server keeps there counts (players, plays, accounts, webhooks), not what the migrations make with
        # a database (its keys, its id, the settings' first rows); a copy of this server's own data (the same database id,
        # an earlier move) is told from another server's; a database a running server works on (its worker's lease held)
        # is refused. Before: any row was another server's data, this server's own copy too, and a live server's
        # database was replaced while it ran on it.
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        self.net.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('internal', 'k', 1)")
        self.net.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"theirs\"', 1)")
        report = move.check_target(s, own_id="mine")
        self.assertTrue(report["ok"], report)
        self.assertEqual((report["has_data"], report["own"]), (False, False))
        # A server's data (seed: its own id, made-up-id, with it).
        self.net.execute("DELETE FROM ServerState WHERE name = 'db_id'")
        seed(self.net, plays=6)
        report = move.check_target(s, own_id="mine")
        self.assertEqual((report["has_data"], report["own"]), (True, False))
        self.assertEqual({k: report["holds"][k] for k in ("players", "plays", "accounts", "webhooks")},
                         {"players": 23, "plays": 6, "accounts": 4, "webhooks": 1})
        # This server's own data there (its id): no other server's.
        report = move.check_target(s, own_id="made-up-id")
        self.assertEqual((report["ok"], report["has_data"], report["own"]), (True, False, True))
        # A server that runs on it: its worker's lease renewed a moment ago.
        now = int(time.time())
        self.net.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1', ?, 'worker')", (now + 25,))
        self.assertEqual(move.check_target(s, own_id="mine")["why"], "in_use")
        # One that stopped without giving it back: its lease ran out.
        self.net.execute("UPDATE Lease SET until = ? WHERE name = 'worker'", (now - 5,))
        self.assertTrue(move.check_target(s, own_id="mine")["ok"])

    def test_where_another_server_ran_goes_and_its_data_stays(self):
        # DB-172: a server that takes another server's data as it is takes out that server's records of where it ran (the
        # address its last start served, its moves), and nothing else; on SQLite and on the run's network database.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                seed(d, plays=3)
                d.executemany("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, 1)",
                              [("address", '{"host": "192.168.1.11:8791"}'),
                               ("address_moved", '{"from": "192.168.1.9:8791", "to": "192.168.1.11:8791", "at": 1}'),
                               ("port_moved", '{"from": 80, "to": 8791, "at": 1}')])
                self.assertEqual(move.forget_place(d), 3)
                self.assertEqual(sorted(r[0] for r in d.rows("SELECT name FROM ServerState")), ["db_id", "notice"])
                self.assertEqual(d.value("SELECT COUNT(*) FROM PlayLog"), 3)
                # DB-188: and the sign-ins that left for a provider from the other server's address, which come back there;
                # the providers themselves and whose person each account is are the data's, and stay.
                self.assertEqual([d.value(f"SELECT COUNT(*) FROM {t}") for t in ("SignInFlow", "IdentityProvider", "IdentityLink")],
                                 [0, 1, 2])
                self.assertEqual(move.forget_place(d), 0)

    def test_this_servers_own_database_with_its_lease_is_no_other_servers(self):
        # DB-166: the database this server runs on (the Change form reaches it another way: its own worker holds the
        # lease there) holds its own data, by its database id: never "another server is using it" (before: refused as in
        # use). Its own lease is there only where it runs (here): one it left was given back at its stop (DB-174).
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        # This server's data there (seed: its id, made-up-id), its worker's lease renewed a moment ago.
        seed(self.net, plays=6)
        now = int(time.time())
        self.net.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1', ?, 'worker')", (now + 25,))
        report = move.check_target(s, own_id="made-up-id", here=True)
        self.assertEqual((report["ok"], report["why"], report["own"], report["has_data"]), (True, None, True, False), report)
        # The same lease for another server (another id): in use, refused.
        self.assertEqual(move.check_target(s, own_id="mine")["why"], "in_use")
        # A server that cannot tell its own id (none given): in use as well, never taken for its own.
        self.assertEqual(move.check_target(s)["why"], "in_use")

    def test_a_server_that_took_this_servers_data_is_another_server(self):
        # DB-176: a server that took this server's data as it is ("Use the data there") shares its database id, and its
        # own starts note its own address there. Its data is another server's, running or stopped: while its worker
        # holds the lease, a move there is refused as in use; once it stopped, the data there is another server's (a move
        # asks, and keeps it in a backup before a replace). Before: the id alone made it this server's own copy, and a
        # move replaced that server's data, running or stopped, with no question and no backup.
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        # This server's id there (seed: made-up-id), the other server's address, its worker on it (its own holder).
        seed(self.net, plays=6)
        self.net.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', ?, 1)",
                         ('{"host": "192.168.1.22:8791"}',))
        now = int(time.time())
        self.net.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'other-pc:41:ab12cd34', ?, "
                         "'worker')", (now + 25,))
        own = "192.168.1.10:8791"
        report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["ok"], report["why"], report["holds"]), (False, "in_use", {}), report)
        # That server stopped (its lease given back): its data still, never this server's copy.
        self.net.execute("DELETE FROM Lease WHERE name = 'worker'")
        report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["ok"], report["own"], report["has_data"]), (True, False, True), report)
        # This server's own address there (an earlier copy of its data), or no address given: its own, as before.
        self.net.execute("UPDATE ServerState SET value = ? WHERE name = 'address'", (f'{{"host": "{own}"}}',))
        report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["own"], report["has_data"]), (True, False), report)

    def test_a_lease_this_server_left_and_one_renewed(self):
        # DB-177: on this server's own data (its id, its address), a lease that is not renewed while the check watches is
        # the one this server left (a move's restart, whose hold kept it from giving it back; a run that ended at once):
        # a move back goes ahead at once (before: "another OpenDMTQ server is using it now" for up to 30 s); one renewed
        # meanwhile is this server's own database reached by another name ("same").
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        own = "192.168.1.10:8791"
        seed(self.net, plays=6)
        self.net.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', ?, 1)",
                         (f'{{"host": "{own}"}}',))
        now = int(time.time())
        # Left: its time shorter than a renewal leaves (renewed every 10 s for 30 s): the check need not wait.
        self.net.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1:77:old', ?, 'worker')",
                         (now + 15,))
        started = time.monotonic()
        report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["ok"], report["why"], report["own"]), (True, None, True), report)
        self.assertLess(time.monotonic() - started, 5)
        # Renewed while the check watches (each look a second on, as a running worker does): this server, on it now.
        self.net.execute("UPDATE Lease SET until = ? WHERE name = 'worker'", (now + 28,))
        bump = lambda seconds: self.net.execute("UPDATE Lease SET until = until + 5 WHERE name = 'worker'")
        clock = mock.Mock(wraps=time)
        clock.sleep = bump
        with mock.patch.object(move, "time", clock):
            report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["ok"], report["why"]), (False, "same"), report)
        # Left a moment ago (its time as long as a renewal leaves), not renewed: said so once the watch ends.
        self.net.execute("UPDATE Lease SET until = ? WHERE name = 'worker'", (int(time.time()) + 28,))
        with mock.patch.object(move, "LEASE_WATCH", 2):
            report = move.check_target(s, own_id="made-up-id", own_address=own)
        self.assertEqual((report["ok"], report["own"]), (True, True), report)

    def test_one_database_by_two_names(self):
        # DB-178: the database this server runs on, named another way (its server's name for its address), running or
        # stopped: told by a lease written through the server's own settings and read there, whatever the names. A move
        # there is refused as no other (same; before, with the server stopped, a move copied the database onto itself: its
        # tables emptied, then filled again), a change of how it is reached and a test take it as the server's own. Another
        # database never is, and nothing stays of the look.
        s = backend_settings()
        if s is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        own = "192.168.1.10:8791"
        seed(self.net, plays=6)
        self.net.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', ?, 1)",
                         (f'{{"host": "{own}"}}',))
        for running in (False, True):
            if running:
                self.net.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1:9:now', ?, 'worker')",
                                 (int(time.time()) + 28,))
            report = move.check_target(s, own_id="made-up-id", own_address=own, own=s)
            self.assertEqual((report["ok"], report["why"], report["here"]), (False, "same", False), (running, report))
            report = move.check_target(s, own_id="made-up-id", own_address=own, own=s, change=True)
            self.assertEqual((report["ok"], report["why"], report["here"], report["own"]), (True, None, True, True),
                             (running, report))
            self.assertEqual(report["address"], own)
        self.assertEqual([r[0] for r in self.net.rows("SELECT name FROM Lease")], ["worker"])
        # Another database: never the same. One that does not answer, or cannot be written to: not told.
        self.assertIs(move.one_database(self.lite.settings, self.net), False)
        self.assertIsNone(move.one_database(sqlite_settings(self.folder, "no-such-folder/none.db3"), self.net))
        self.assertEqual(self.lite.value("SELECT COUNT(*) FROM Lease"), 0)

    def test_the_leases_an_earlier_run_left_are_gone_from_where_a_move_goes(self):
        # DB-179: a move's restart cannot give the old database's leases back (its hold refuses the write): the worker's
        # (30 s) and a restore's (60 s), which no backup, restore or move runs beside. A move back clears them with its
        # copy, and a server that takes another's data as it is clears that server's (before: the server back on that
        # database refused every backup, restore and move for up to a minute, "busy with a restore, a backup or another
        # move").
        seed(self.lite, plays=2)
        path = os.path.join(self.folder, "leases.db3")
        move.snapshot(self.lite, path, whole=True)
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                for take in (lambda: move.load(d, path), lambda: move.forget_place(d)):
                    d.execute("DELETE FROM Lease")
                    d.executemany("INSERT INTO Lease (name, holder, until, note) VALUES (?, 'host-1:77:old', ?, '')",
                                  [("worker", int(time.time()) + 25), ("restore", int(time.time()) + 55)])
                    take()
                    self.assertEqual(d.value("SELECT COUNT(*) FROM Lease"), 0)

    def test_a_restored_database_always_has_an_id(self):
        # DB-180: a restore where the live database is gone or damaged keeps nothing of it, and the restored one still has
        # its id: the backup's, or a new one where the backup has none (before: none at all with Docker Compose's restore
        # of a lost file, and from then on no cache and no telling this server's own data apart).
        restored = dbm.Database.connect(sqlite_settings(self.folder, "id.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        seed(restored, plays=1)
        restored.write("restore", lambda tx: move.put_kept(tx, move.KEPT_NOTHING))
        self.assertEqual(move.database_id(restored), "made-up-id")
        restored.execute("DELETE FROM ServerState WHERE name = 'db_id'")
        restored.write("restore", lambda tx: move.put_kept(tx, move.KEPT_NOTHING))
        self.assertRegex(move.database_id(restored), r"^[0-9a-f]{16}$")
        # Today's id where today's server has one: never the backup's.
        restored.write("restore", lambda tx: move.put_kept(tx, dict(move.KEPT_NOTHING, state=[
            {"name": "db_id", "value": '"today"', "changed_at": 1}])))
        self.assertEqual(move.database_id(restored), "today")


def keep_fixture(live, backup):
    """Today's server (live) and a backup's database (backup), as the keep rules' test has them."""
    live.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, 'one', '1', 'p1', 'u1')")
    live.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t1', 'now', 'read', 'h1', "
                 "'Ann', 0, 5)")
    live.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Ann', 'new-pass', 1, 1)")
    put_provider(live, "p1", "Today's", "v1:today", off=1)
    live.execute("INSERT INTO IdentityLink (provider, subject, account, made_at) VALUES ('p1', 'ann', 'Ann', 5)")
    live.execute("INSERT INTO SignInFlow (state_hash, provider, door, nonce, verifier, return_url, carry, expires) VALUES "
                 "('f1', 'p1', 'site', 'n', 'v', 'u', '{}', 5)")
    live.execute("INSERT INTO SignInEvent (at, provider, door, outcome) VALUES (5, 'p1', 'site', 'ok')")
    live.execute("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES ('https://chat.example/today', 'slack', "
                 "'en', '[]', 1)")
    live.execute("INSERT INTO SignIn (access, puid, at, key, guid) VALUES ('s1', 'p1', 10, 'k1', 1), ('s2', 'p9', 11, 'k2', 9), "
                 "('s3', 'p1', 12, NULL, NULL)")
    live.execute("INSERT INTO LiveSwitch (guid, live) VALUES (1, 1)")
    live.execute("INSERT INTO LiveSetting (name, value) VALUES ('on', '0')")
    live.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', '\"today\"', 1), ('db_id', '\"live\"', 1), "
                 "('address', '\"192.168.1.10:8791\"', 1)")
    live.execute("INSERT INTO MemberNumber (last) VALUES (50)")
    live.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('site_cookie', 'today-key', 1)")
    live.execute("INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES ('h', 'Ann', 1, 2)")
    live.execute("UPDATE BoardStamp SET n = n + 40")
    backup.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, 'one', '1', 'p1', 'u1'), "
                   "(2, 'two', '2', 'p2', 'u2')")
    backup.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t0', 'old', 'write', "
                   "'h0', 'Ann', 0, 1)")
    backup.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Ann', 'old-pass', 1, 1), ('bob', 'x', 0, 2)")
    # The same provider as it was then (on, with another secret), one removed since; and whose each account was.
    put_provider(backup, "p1", "Then", "v1:then")
    put_provider(backup, "p0", "Removed since", "v1:gone")
    backup.execute("INSERT INTO IdentityLink (provider, subject, account, made_at) VALUES ('p1', 'someone else', 'Ann', 1), "
                   "('p0', 'bob', 'BOB', 1), ('p9', 'nobody', 'bob', 1), ('p1', 'gone', 'carol', 1)")
    backup.execute("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES ('https://chat.example/old', 'discord', "
                   "'en', '[]', 1)")
    backup.execute("INSERT INTO WebhookMessage (hook, key, kind, event, made_at, next_at) VALUES (1, 'k', 'd', 'e', 1, 1.5)")
    backup.execute("INSERT INTO SignIn (access, puid, at) VALUES ('old', 'p2', 1)")
    backup.execute("INSERT INTO LiveSwitch (guid, live) VALUES (2, 1)")
    backup.execute("INSERT INTO LiveSetting (name, value) VALUES ('on', '1')")
    backup.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', '\"backup\"', 1), "
                   "('db_id', '\"old\"', 1)")
    backup.execute("INSERT INTO MemberNumber (last) VALUES (10)")


def check_kept(test, d, private=True):
    """The keep rules' outcome in d, the restored database."""
    rows = lambda text: [tuple(r) for r in d.rows(text)]
    test.assertEqual(rows("SELECT id, name FROM ApiToken"), [("t1", "now")])
    test.assertEqual(rows("SELECT name, pass FROM SiteUser"), [("Ann", "new-pass")])
    # DB-183: the sign-in providers today's (one switched off since stays off, one removed since stays removed), and whose
    # person each of today's accounts is.
    test.assertEqual(rows("SELECT id, name, off, secrets FROM IdentityProvider"),
                     [("p1", "Today's", 1, '{"client_secret":"v1:today"}')])
    test.assertEqual(rows("SELECT provider, subject, account FROM IdentityLink"), [("p1", "ann", "Ann")])
    test.assertEqual(rows("SELECT url FROM Webhook"), [("https://chat.example/today",)])
    test.assertEqual(rows("SELECT COUNT(*) FROM WebhookMessage"), [(0,)])
    test.assertEqual(rows("SELECT access FROM SignIn ORDER BY access"), [("s1",), ("s3",)])
    test.assertEqual(rows("SELECT guid, live FROM LiveSwitch"), [(1, 1)])
    test.assertEqual(rows("SELECT value FROM LiveSetting WHERE name = 'on'"), [("0",)])
    test.assertEqual(rows("SELECT name, value FROM ServerState ORDER BY name"),
                     [("address", '"192.168.1.10:8791"'), ("db_id", '"live"'), ("notice", '"backup"')])
    test.assertEqual(rows("SELECT last FROM MemberNumber"), [(50,)])
    test.assertEqual(rows("SELECT id FROM Member ORDER BY id"), [(1,), (2,)])
    test.assertGreaterEqual(d.value("SELECT SUM(n) FROM BoardStamp"), 40 + move.STAMP_MARGIN)
    if private:
        test.assertEqual(rows("SELECT secret FROM ServerKey"), [("today-key",)])
        test.assertEqual(rows("SELECT who FROM AdminSession"), [("Ann",)])
    # What a backup never has of the providers: a sign-in under way and the record, today's as they were.
    test.assertEqual(rows("SELECT (SELECT COUNT(*) FROM SignInFlow), (SELECT COUNT(*) FROM SignInEvent)"), [(1, 1)])


def backup_kept(test, d):
    """The backup's tokens, sign-ins and broadcast switches and settings in d (keep_fixture's backup), as a server with
    nothing of its own keeps them."""
    rows = lambda text: [tuple(r) for r in d.rows(text)]
    test.assertEqual(rows("SELECT id, name FROM ApiToken"), [("t0", "old")])
    # DB-184: its sign-in providers and whose its accounts are, but no link whose provider or account it does not have.
    test.assertEqual(rows("SELECT id, name FROM IdentityProvider ORDER BY id"), [("p0", "Removed since"), ("p1", "Then")])
    test.assertEqual(rows("SELECT provider, subject, account FROM IdentityLink ORDER BY provider"),
                     [("p0", "bob", "BOB"), ("p1", "someone else", "Ann")])
    test.assertEqual(rows("SELECT access, puid FROM SignIn"), [("old", "p2")])
    test.assertEqual(rows("SELECT guid, live FROM LiveSwitch"), [(2, 1)])
    test.assertEqual(rows("SELECT value FROM LiveSetting WHERE name = 'on'"), [("1",)])


# Where a person signs in at the services that both servers of services_fixture() have: one client at one issuer, one directory
# by two of its addresses.
ISSUER = {"issuer": "https://id.example.com/realms/main", "client_id": "opendmtq"}
DIRECTORY = {"urls": ["ldaps://ldap.example.com"], "base": "dc=example,dc=com"}


def services_fixture(live, backup, attr_id="entryUUID"):
    """A new server whose owner set its sign-in services up, and where four people signed in for the first time (live); and the
    backup of another server that people sign in to through the same services, under other ids of theirs (backup)."""
    put_provider(live, "here", "Keycloak", seal(live, "here", "client_secret", **ISSUER), key="keycloak", position=0, **ISSUER)
    put_provider(live, "library", "Library", seal(live, "library", "bind_password", **DIRECTORY), **DIRECTORY, attr_id="entryUUID")
    live.executemany("INSERT INTO SiteUser (name, pass, note, admin, created_at, signed_in_at, admin_by, admin_until) VALUES (?, ?, ?, ?, 50, 60, ?, ?)",
                     [("sena", "external:now-1", "Keycloak", 1, "here", 4000000000), ("Juno", "external:now-2", "Library", 0, "", None),
                      ("mina", "external:now-3", "Keycloak", 0, "", None), ("bora", "external:now-4", "Keycloak", 0, "", None)])
    live.executemany("INSERT INTO IdentityLink (provider, subject, account, name, made_at, last_at) VALUES (?, ?, ?, '', 50, 60)",
                     [("here", "s-1", "sena"), ("library", "u-2", "Juno"), ("here", "s-3", "mina"), ("here", "s-4", "bora")])
    backup.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, 'one', '1', 'p1', 'u1'), (2, 'two', '2', 'p2', 'u2')")
    put_provider(backup, "there", "Keycloak", seal(backup, "there", "client_secret", **ISSUER), key="keycloak", position=0,
                 issuer=ISSUER["issuer"] + "/", client_id="opendmtq")
    shelves = {"urls": ["ldap://other.example.com", "ldap://LDAP.example.com:389"], "base": "ou=people, dc=example, dc=com"}
    put_provider(backup, "shelves", "Directory", seal(backup, "shelves", "bind_password", **shelves), position=1, attr_id=attr_id, **shelves)
    books = {"issuer": "https://accounts.example.net", "client_id": "books"}
    put_provider(backup, "books", "library", seal(backup, "books", "client_secret", **books), key="google", position=2, **books)
    backup.executemany("INSERT INTO SiteUser (name, pass, note, admin, created_at, guid, admin_by, admin_until) VALUES (?, ?, '', ?, 5, ?, ?, ?)",
                       [("sena", "pbkdf2_sha256$sena's own", 1, 1, "there", 1700000000), ("juno", "external:then", 0, 2, "", None),
                        ("bora", "pbkdf2_sha256$another bora's", 0, None, "", None), ("rumi", "external:then", 1, None, "", None)])
    backup.executemany("INSERT INTO IdentityLink (provider, subject, account, name, made_at, last_at) VALUES (?, ?, ?, '', 5, 6)",
                       [("there", "s-1", "sena"), ("shelves", "u-2", "juno"), ("books", "b-1", "rumi")])


def seal(d, provider, name, **settings):
    """A secret typed for the address in these settings, sealed with d's own key, which is made with the first."""
    return sealing.seal(d, provider, name, "a made-up secret", providers.sent_to("ldap" if "urls" in settings else "oidc", settings, name))


def check_services(test, d, said):
    """Every service once, each person with the account they had, and what the owner reads (services_fixture())."""
    rows = lambda text: [tuple(r) for r in d.rows(text)]
    # DB-200: this server's own service where both have it, with the name, the order, the secret and the return address it has here;
    # one that only the backup has comes with a name of its own.
    test.assertEqual(rows("SELECT id, name, callback FROM IdentityProvider ORDER BY position"),
                     [("here", "Keycloak", "keycloak"), ("library", "Library", ""), ("books", "library 2", "google")])
    test.assertEqual(rows("SELECT provider, subject, account FROM IdentityLink ORDER BY subject"),
                     [("books", "b-1", "rumi"), ("here", "s-1", "sena"), ("here", "s-3", "mina"), ("library", "u-2", "juno")])
    # DB-201: the backup's accounts, also of the people who had signed in here: with their password and their player. Who came
    # through a service alone is signed in still; whom the backup does not know has the account of that sign-in, but for the one whose
    # ID another has there.
    test.assertEqual(rows("SELECT name, pass, guid FROM SiteUser ORDER BY name"),
                     [("bora", "pbkdf2_sha256$another bora's", None), ("juno", "external:now-2", 2), ("mina", "external:now-3", None),
                      ("rumi", "external:then", None), ("sena", "pbkdf2_sha256$sena's own", 1)])
    # The admin rights that a service's rules gave are the ones of the last sign-in; the ones the owner gave are the backup's.
    test.assertEqual(rows("SELECT name, admin_by, admin_until FROM SiteUser WHERE admin = 1 ORDER BY name"),
                     [("rumi", "", None), ("sena", "here", 4000000000)])
    # DB-202: what is left to do: the one secret that came with the backup.
    test.assertEqual(said, {"accounts_left": 0, "providers_left": [], "providers_named": [["library", "library 2"]],
                            "secrets": [{"name": "library 2", "kind": "oidc", "secrets": ["client_secret"]}]})


@unittest.skipUnless(providers.library("oidc"), "needs cryptography (in the tools image)")
class RestoresWithServices(FreshDatabases):
    """DB-200 to DB-204: a backup restored on a server whose sign-in services are set up already, people signed in or not."""

    def backup(self, name="services.db3"):
        """Another database, as a backup's."""
        d = dbm.Database.connect(sqlite_settings(self.folder, name), "test", schema=self.schema, create=True)
        self.addCleanup(d.close)
        make_schema(d, self.schema)
        return d

    def restored(self, backup):
        """The backup with what self.lite keeps, twice, as the admin pages' restore does it: before the swap, and at its lock. What
        the first said, and what the second says of the secrets."""
        first = backup.write("restore", lambda tx: move.put_kept(tx, move.read_kept(self.lite)))
        again = backup.write("restore", lambda tx: move.put_kept(tx, move.read_kept(self.lite)))
        self.assertEqual(first["secrets"], again["secrets"])
        return first

    def test_the_same_services_are_one_and_everyone_has_their_account(self):
        backup = self.backup()
        services_fixture(self.lite, backup)
        check_services(self, backup, self.restored(backup))

    def test_a_directory_whose_people_are_known_by_another_attribute(self):
        # The backup's people are known by what its own setting names: this server's takes it over, and who signed in here by the
        # other one is nobody's person any more. (Their next sign-in makes them again what it made.)
        backup = self.backup()
        services_fixture(self.lite, backup, attr_id="uid")
        backup.execute("UPDATE IdentityLink SET subject = 'juno' WHERE subject = 'u-2'")
        self.restored(backup)
        self.assertEqual([json.loads(r[0]).get("attr_id") for r in backup.rows("SELECT settings FROM IdentityProvider ORDER BY position")],
                         [None, "uid", None])
        self.assertEqual([tuple(r) for r in backup.rows("SELECT subject, account FROM IdentityLink WHERE provider = 'library'")], [("juno", "juno")])
        self.assertEqual(backup.value("SELECT pass FROM SiteUser WHERE name = 'juno'"), "external:then")

    def test_what_is_another_service(self):
        # Another client (some services give a person another lasting id at each), another issuer, another directory, another tree
        # of the same one: none of them is taken for this server's.
        same = providers.same_service
        oidc = {**presets.of_kind("oidc"), **ISSUER}
        ldap = {**presets.of_kind("ldap"), **DIRECTORY}
        self.assertTrue(same("oidc", oidc, dict(oidc, issuer=ISSUER["issuer"] + "/")))
        self.assertFalse(same("oidc", oidc, dict(oidc, client_id="another")))
        self.assertFalse(same("oidc", oidc, dict(oidc, issuer="https://id.example.com/realms/other")))
        self.assertTrue(same("ldap", ldap, dict(ldap, base="ou=people,dc=example,dc=com", urls=["ldap://ldap.example.com"])))
        self.assertTrue(same("ldap", ldap, dict(ldap, base="")))
        self.assertTrue(same("ldap", ldap, dict(ldap, attr_id="uid")))
        self.assertFalse(same("ldap", ldap, dict(ldap, urls=["ldaps://ldap.example.net"])))
        self.assertFalse(same("ldap", ldap, dict(ldap, base="dc=another,dc=com")))
        # Rows with nothing in them are no service at all.
        self.assertFalse(same("oidc", presets.of_kind("oidc"), presets.of_kind("oidc")))
        self.assertFalse(same("ldap", presets.of_kind("ldap"), presets.of_kind("ldap")))

    def test_an_account_the_server_has_for_its_own(self):
        # DB-203: one account that is more than a first sign-in (a password, a player, a token, rights or a ban of the owner's) and the
        # server keeps its accounts and services; what of the backup did not come is said.
        for what, statement in (("a password", "UPDATE SiteUser SET pass = 'pbkdf2_sha256$x' WHERE name = 'mina'"),
                                ("a player", "UPDATE SiteUser SET guid = 9 WHERE name = 'mina'"),
                                ("rights the owner gave", "UPDATE SiteUser SET admin = 1 WHERE name = 'mina'"),
                                ("switched off", "UPDATE SiteUser SET off = 1 WHERE name = 'mina'"),
                                ("a token", "INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t', 't', 'read', 'h', 'MINA', 0, 1)")):
            with self.subTest(what):
                live, backup = self.backup(f"live-{what}.db3"), self.backup(f"backup-{what}.db3")
                services_fixture(live, backup)
                live.execute(statement)
                said = backup.write("restore", lambda tx: move.put_kept(tx, move.read_kept(live)))
                self.assertEqual([r[0] for r in backup.rows("SELECT name FROM SiteUser ORDER BY name")], ["bora", "Juno", "mina", "sena"])
                self.assertEqual([r[0] for r in backup.rows("SELECT name FROM IdentityProvider ORDER BY position")], ["Keycloak", "Library"])
                self.assertEqual(said, {"accounts_left": 1, "providers_left": ["library"], "providers_named": [], "secrets": []})

    def test_a_server_with_players_and_nobody_but_visitors(self):
        # DB-204: a server that was played on keeps its services, and has no account of its own: the backup's come, their people at
        # the services that are here.
        backup = self.backup()
        services_fixture(self.lite, backup)
        self.lite.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, 'one', '1', 'p1', 'u1')")
        said = self.restored(backup)
        self.assertEqual([tuple(r) for r in backup.rows("SELECT provider, account FROM IdentityLink ORDER BY account")],
                         [("library", "juno"), ("here", "mina"), ("here", "sena")])
        self.assertEqual((said["accounts_left"], said["providers_left"], said["secrets"]), (0, ["library"], []))

    def test_a_secret_of_another_address(self):
        # DB-202: a secret whose key is here, in a row that has another address than it was typed for: it is sent to nobody there, and
        # the restore names the service as one whose secret is entered again.
        key = {sealing.KEY: "0f" * 32}
        self.lite.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES (?, ?, 1)", (sealing.KEY, key[sealing.KEY]))
        backup = self.backup()
        backup.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES (?, ?, 1)", (sealing.KEY, key[sealing.KEY]))
        put_provider(backup, "a", "Keycloak", seal(backup, "a", "client_secret", **ISSUER), position=1, **ISSUER)
        put_provider(backup, "b", "Directory", seal(backup, "b", "bind_password", **DIRECTORY), position=2, **DIRECTORY)
        self.assertEqual(move.unread_secrets(backup), [])
        for row, settings in (("a", dict(ISSUER, issuer="https://id.example.net")), ("b", dict(DIRECTORY, urls=["ldaps://ldap.example.net"]))):
            backup.execute("UPDATE IdentityProvider SET settings = ? WHERE id = ?", (json.dumps(settings), row))
        self.assertEqual(move.unread_secrets(backup), [{"name": "Keycloak", "kind": "oidc", "secrets": ["client_secret"]},
                                                       {"name": "Directory", "kind": "ldap", "secrets": ["bind_password"]}])

    def test_the_same_service_twice_in_a_backup(self):
        # A backup of a server that had one service twice (a restore made two of it before): one here, and who signed in through both
        # has the account they used last.
        backup = self.backup()
        services_fixture(self.lite, backup)
        put_provider(backup, "twice", "Keycloak 2", seal(backup, "twice", "client_secret", **ISSUER), key="keycloak-2", position=3, **ISSUER)
        backup.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES ('sena-3', 'external:then', 7)")
        backup.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at, last_at) VALUES ('twice', 's-1', 'sena-3', '', 7, 5)")
        self.restored(backup)
        self.assertEqual([tuple(r) for r in backup.rows("SELECT account FROM IdentityLink WHERE subject = 's-1'")], [("sena",)])
        self.assertEqual(backup.value("SELECT COUNT(*) FROM IdentityProvider"), 3)

    def test_the_live_file_of_an_older_release(self):
        # DB-205: restored with a new release over a server that was not started with it yet: its file still lacks the columns the
        # release adds. Its accounts stay all the same (before, none of them could be read, and the backup's took their place).
        live, backup = self.backup("older.db3"), self.backup()
        services_fixture(self._other(), backup)
        live.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES ('here-since', 'pbkdf2_sha256$x', 1)")
        for table, column in (("SiteUser", "admin_by"), ("SiteUser", "admin_until")):
            live.raw.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        live.raw.execute("DROP TABLE IdentityProvider")
        live.raw.execute("DROP TABLE IdentityLink")
        live.raw.commit()
        said = backup.write("restore", lambda tx: move.put_kept(tx, move.read_kept(live)))
        self.assertEqual([tuple(r) for r in backup.rows("SELECT name, pass, admin, admin_by, admin_until FROM SiteUser")],
                         [("here-since", "pbkdf2_sha256$x", 0, "", None)])
        self.assertEqual(said["accounts_left"], 4)

    def _other(self):
        """A database for the half of a fixture that a test does not need."""
        return self.backup("other.db3")


class KeepRules(FreshDatabases):
    """DB-110: what of today's server a restored database keeps (admin/backups.py's and keep_tokens.py's rules, once):
    today's tokens, accounts (the backup's when the server has none), webhooks (the backup's on a server with nothing of
    its own) with no queue, sign-ins of the players the backup has, broadcast switches and settings, ServerState but the
    notice, the keys and sessions, the highest player number, and a change number past today's."""

    def test_on_sqlite(self):
        live = self.lite
        restored = dbm.Database.connect(sqlite_settings(self.folder, "restored.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(live, restored)
        kept = move.read_kept(live)
        self.assertFalse(kept["empty"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        check_kept(self, restored)

    def test_a_new_server_keeps_the_backups_accounts_and_webhooks(self):
        restored = dbm.Database.connect(sqlite_settings(self.folder, "fresh.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        # Today's server is self.lite, empty: the fixture's rows of today go elsewhere, the backup's into restored.
        keep_fixture(self._scratch(), restored)
        kept = move.read_kept(self.lite)
        self.assertTrue(kept["empty"])
        self.assertIsNone(kept["accounts"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        self.assertEqual([r[0] for r in restored.rows("SELECT name FROM SiteUser ORDER BY name")], ["Ann", "bob"])
        self.assertEqual([r[0] for r in restored.rows("SELECT url FROM Webhook")], ["https://chat.example/old"])
        self.assertEqual(restored.value("SELECT COUNT(*) FROM WebhookMessage"), 0)
        # DB-140: and, being a server's whole data then (a move by a backup and its restore), the backup's API tokens, its
        # players' game sign-ins and the broadcasts' switches and settings: none of them lost by the move.
        backup_kept(self, restored)
        # A damaged database set aside leaves nothing either: the backup's stay.
        restored.write("restore", lambda tx: move.put_kept(tx, move.KEPT_NOTHING))
        backup_kept(self, restored)

    def test_a_new_server_keeps_the_backups_broadcasts_over_its_first_looks_own(self):
        # DB-164: a new server whose pages wrote the broadcasts' first rows at their first look (on: 0), nothing of its
        # own otherwise: the backup's broadcasts (on: 1) and switches come back (before: broadcasts off for the whole
        # server after the restore of a 0.10.0, 0.11.3 or 0.12.0 backup).
        restored = dbm.Database.connect(sqlite_settings(self.folder, "fresh-live.db3"), "test", schema=self.schema,
                                        create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(self._scratch(), restored)
        self.lite.execute("INSERT INTO LiveSetting (name, value) VALUES ('on', '0')")
        kept = move.read_kept(self.lite)
        self.assertTrue(kept["empty"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        backup_kept(self, restored)

    def test_a_new_server_keeps_a_token_made_on_it_beside_the_backups(self):
        # DB-141: a token made on the new server before the restore (the one the restore is asked with through the API)
        # stays beside the backup's; one of the same id is the server's own.
        restored = dbm.Database.connect(sqlite_settings(self.folder, "fresh2.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(self._scratch(), restored)
        self.lite.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t9', 'move', "
                          "'write', 'h9', 'admin', 1, 9)")
        kept = move.read_kept(self.lite)
        self.assertTrue(kept["empty"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        self.assertEqual([tuple(r) for r in restored.rows("SELECT id, name FROM ApiToken ORDER BY id")],
                         [("t0", "old"), ("t9", "move")])

    def test_a_token_revoked_here_stays_revoked(self):
        # DB-214: on a server with nothing of its own but that the owner ended the backup's token here, the backup's other tokens come and that
        # one does not; nor does a second restore bring it.
        restored = dbm.Database.connect(sqlite_settings(self.folder, "revoked.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(self._scratch(), restored)
        restored.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t5', 'other', 'read', 'h5', 'admin', 1, 1)")
        self.lite.execute("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t0', 'old', 'write', 'h0', 'Ann', 0, 1)")
        self.lite.write("revoke", lambda tx: shared.end_tokens(tx, ["t0"]))
        self.assertEqual(self.lite.value("SELECT COUNT(*) FROM ApiToken"), 0)
        kept = move.read_kept(self.lite)
        self.assertTrue(kept["new"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        self.assertEqual([r[0] for r in restored.rows("SELECT id FROM ApiToken")], ["t5"])
        # What says so is the server's from then on.
        self.assertEqual(restored.value("SELECT value FROM ServerState WHERE name = 'token_ended:t0'"), "1")

    def test_a_server_whose_season_was_started_over_is_no_new_one(self):
        # DB-214: its players, plays and accounts deleted, it has nobody: the backup's accounts come, as the way to have them again, but its API
        # tokens, webhooks and broadcasts are the owner's of today, those that are no more among them.
        server = {"a number handed out": "INSERT INTO MemberNumber (last) VALUES (50)",
                  "a player's phone, its number in text": "INSERT INTO SignIn (access, puid, at, key, guid) VALUES ('s', 'p', 1, 'k', 12)"}
        for what, statement in server.items():
            with self.subTest(what):
                live = dbm.Database.connect(sqlite_settings(self.folder, f"live {len(what)}.db3"), "test", schema=self.schema, create=True)
                self.addCleanup(live.close)
                make_schema(live, self.schema)
                restored = dbm.Database.connect(sqlite_settings(self.folder, f"season {len(what)}.db3"), "test", schema=self.schema, create=True)
                self.addCleanup(restored.close)
                make_schema(restored, self.schema)
                keep_fixture(self._scratch(), restored)
                live.execute(statement)
                live.execute("INSERT INTO LiveSetting (name, value) VALUES ('on', '0')")
                kept = move.read_kept(live)
                self.assertEqual((kept["empty"], kept["new"]), (True, False))
                restored.write("restore", lambda tx: move.put_kept(tx, kept))
                self.assertEqual([r[0] for r in restored.rows("SELECT name FROM SiteUser ORDER BY name")], ["Ann", "bob"])
                for table in ("ApiToken", "Webhook", "LiveSwitch"):
                    self.assertEqual(restored.value(f"SELECT COUNT(*) FROM {table}"), 0, table)
                self.assertEqual(restored.value("SELECT value FROM LiveSetting WHERE name = 'on'"), "0")

    def test_the_servers_own_check_makes_no_server_an_old_one(self):
        # The health check's account is a player's row with the first number: a server nobody ever played on takes everything of the backup.
        self.lite.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, '', '1', 'p', ?)", (move.CHECK_UDID,))
        self.lite.execute("INSERT INTO MemberNumber (last) VALUES (1)")
        self.assertFalse(move.anyone_was_here(self.lite))
        self.lite.execute("UPDATE MemberNumber SET last = 2")
        self.assertTrue(move.anyone_was_here(self.lite))

    def test_a_new_server_keeps_a_provider_set_up_on_it_beside_the_backups(self):
        # DB-185: an owner who set up a sign-in provider on the new server before the restore signs in through it after;
        # one of the backup's own id is the server's own, with the secret that opens here. The accounts are the backup's. Two of one
        # return address: the one in use here keeps it.
        restored = dbm.Database.connect(sqlite_settings(self.folder, "fresh3.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(self._scratch(), restored)
        restored.execute("UPDATE IdentityProvider SET callback = CASE id WHEN 'p0' THEN 'keycloak' ELSE 'keycloak-2' END")
        put_provider(self.lite, "p1", "Typed here again", "v1:here", key="keycloak-2")
        put_provider(self.lite, "p5", "Set up here", "v1:here too", key="keycloak")
        kept = move.read_kept(self.lite)
        self.assertTrue(kept["empty"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        self.assertEqual([tuple(r) for r in restored.rows("SELECT id, name, callback FROM IdentityProvider ORDER BY id")],
                         [("p0", "Removed since", "keycloak-3"), ("p1", "Typed here again", "keycloak-2"), ("p5", "Set up here", "keycloak")])
        self.assertEqual([tuple(r) for r in restored.rows("SELECT provider, account FROM IdentityLink ORDER BY provider")],
                         [("p0", "BOB"), ("p1", "Ann")])

    def test_a_server_with_no_account_takes_the_backups_with_its_own_providers(self):
        # DB-186: a server with players and no account (its providers and webhooks today's) takes the backup's accounts, and
        # of whose they were at a provider what is there still.
        restored = dbm.Database.connect(sqlite_settings(self.folder, "fresh4.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(restored.close)
        make_schema(restored, self.schema)
        keep_fixture(self._scratch(), restored)
        put_provider(self.lite, "p1", "Today's", "v1:today")
        self.lite.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (1, 'one', '1', 'p1', 'u1')")
        kept = move.read_kept(self.lite)
        self.assertFalse(kept["empty"])
        restored.write("restore", lambda tx: move.put_kept(tx, kept))
        self.assertEqual([tuple(r) for r in restored.rows("SELECT id, name FROM IdentityProvider")], [("p1", "Today's")])
        self.assertEqual([tuple(r) for r in restored.rows("SELECT provider, account FROM IdentityLink")], [("p1", "Ann")])

    def _scratch(self):
        """A database the fixture's today's rows go into when today's server is meant to be empty."""
        scratch = dbm.Database.connect(sqlite_settings(self.folder, "scratch.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(scratch.close)
        make_schema(scratch, self.schema)
        return scratch


class NetworkRestore(FreshDatabases):
    """DB-111, DB-112: a backup restored into a network database in one transaction: the keep rules in place, the tables
    a backup leaves out untouched, a phone's write meanwhile waiting and kept; a database not at the schema's version
    refused."""

    network = True

    def test_restore_into(self):
        backup = dbm.Database.connect(sqlite_settings(self.folder, "backup.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(backup.close)
        make_schema(backup, self.schema)
        keep_fixture(self.net, backup)
        backup.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                           "(1, ?, 1, 'A', 1, 0, 1)", [(p,) for p in range(30)])
        path = os.path.join(self.folder, "backup-snap.db3")
        move.snapshot(backup, path)
        writer = self.connect()
        done = {}

        def phone():
            # A phone's save while the restore runs: it waits at the global guard, and its row is there after.
            time.sleep(0.05)
            writer.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES "
                           "(1, 999, 1, 'A', 1, 0, 2)")
            done["at"] = time.monotonic()

        t = threading.Thread(target=phone)
        t.start()
        counts, _ = move.restore_into(self.net, path)
        restored_at = time.monotonic()
        t.join(30)
        self.assertEqual(counts["PlayLog"], 30)
        check_kept(self, self.net)
        self.assertEqual(self.net.value("SELECT COUNT(*) FROM PlayLog"), 31)
        self.assertEqual(self.net.value("SELECT COUNT(*) FROM PlayLog WHERE pattern_id = 999"), 1)
        self.assertLessEqual(abs(done["at"] - restored_at), 5)

    def test_restore_into_a_new_database(self):
        # DB-142: the Kubernetes way to move (a backup, the upgrade onto a new database server, the restore there): the new
        # database has nothing of its own yet, and keeps the backup's accounts, webhooks, API tokens, its players' game
        # sign-ins and the broadcasts' switches and settings.
        backup = dbm.Database.connect(sqlite_settings(self.folder, "backup-new.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(backup.close)
        make_schema(backup, self.schema)
        keep_fixture(self._scratch(), backup)
        path = os.path.join(self.folder, "backup-new-snap.db3")
        move.snapshot(backup, path)
        self.assertTrue(move.read_kept(self.net)["empty"])
        move.restore_into(self.net, path)
        backup_kept(self, self.net)
        self.assertEqual([tuple(r) for r in self.net.rows("SELECT name FROM SiteUser ORDER BY name")], [("Ann",), ("bob",)])
        self.assertEqual([tuple(r) for r in self.net.rows("SELECT url FROM Webhook")], [("https://chat.example/old",)])

    @unittest.skipUnless(providers.library("oidc"), "needs cryptography (in the tools image)")
    def test_restore_into_a_database_with_the_same_services(self):
        # DB-200 to DB-202 on the run's network database, in place.
        backup = dbm.Database.connect(sqlite_settings(self.folder, "backup-services.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(backup.close)
        make_schema(backup, self.schema)
        services_fixture(self.net, backup)
        path = os.path.join(self.folder, "backup-services-snap.db3")
        move.snapshot(backup, path)
        _, said = move.restore_into(self.net, path)
        check_services(self, self.net, said)

    def _scratch(self):
        """A SQLite database the fixture's today's rows go into when today's server is meant to be empty."""
        scratch = dbm.Database.connect(sqlite_settings(self.folder, "scratch-net.db3"), "test", schema=self.schema, create=True)
        self.addCleanup(scratch.close)
        make_schema(scratch, self.schema)
        return scratch

    def test_refused_off_version(self):
        self.net.execute("DELETE FROM OdqSchema")
        path = os.path.join(self.folder, "any.db3")
        with self.assertRaises(move.MoveError) as caught:
            move.restore_into(self.net, path)
        self.assertEqual(caught.exception.why, "older")
        with self.assertRaises(move.MoveError):
            move.snapshot(self.net, path)


if __name__ == "__main__":
    unittest.main()
