"""Tests for the database's, the cache's and the settings' commands (cli/opendmtq_cli/db.py): what they say, what they
change in .env, and that a move copies the data whole and changes nothing when it stops. The data layer does the work
(tools/opendmtq_tools/data, on SQLite files here); the migrations' runner, PHP's, is stood in for by the schema the
data layer renders, as this PC may have no PHP (tests/host/database.sh runs the real one against MariaDB and
PostgreSQL)."""

import argparse
import importlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

# The data layer, beside the command line in the repository (a host install's Python and the tools container have it).
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(REPO, "tools") not in sys.path:
    sys.path.append(os.path.join(REPO, "tools"))

from opendmtq_cli import app, db, env  # noqa: E402  (after the path above)
from opendmtq_tools.data import schema as data_schema  # noqa: E402


def read(path):
    """A text file's content, the file closed."""
    with open(path, encoding="utf-8") as f:
        return f.read()


# This release's schema, which every database here is at.
VERSION = data_schema.Schema.load().version


def prepared(path, players=0, plays=0):
    """A database file at this release's schema, as setup-db.php makes a new one, with made-up players and plays."""
    s = data_schema.Schema.load()
    con = sqlite3.connect(path)
    for statement in s.create("sqlite"):
        con.execute(statement)
    con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, '0.12.0', 1, 'test')",
                (s.version,))
    for n in range(players):
        con.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)",
                    (n + 1, f"Player {n + 1}", str(n + 1), str(n + 1), f"device-{n + 1}"))
    for n in range(plays):
        con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, played_at) VALUES (?, ?, ?, ?)",
                    (1, 100 + n, 900000 + n, n))
    con.commit()
    con.close()


class Place(db.Place):
    """A host install in a temporary folder: .env, data/, a server that runs or not, the migrations stood in for."""

    def __init__(self, root):
        self.root = root
        self.env_file = os.path.join(root, ".env")
        self.data = os.path.join(root, "data")
        os.makedirs(os.path.join(self.data, "state"), exist_ok=True)
        self.up = False
        # What happened, in order: stop, start, restart, migrate <the database>.
        self.events = []
        self.out = []
        # The figures' answer (fetch()).
        self.answer = (200, "# TYPE opendmtq_uptime_seconds gauge\nopendmtq_uptime_seconds 5\n")
        # A migration that fails, when a test says so.
        self.migration_fails = False

    def values(self):
        return env.load(self.env_file)

    def save(self, updates, drop=()):
        gone = [k for k in drop if k not in updates]
        if gone:
            env.drop(self.env_file, gone)
        if updates:
            env.save(self.env_file, updates)

    def environ(self):
        values = self.values()
        out = {k: values[k] for k in db.PART_KEYS if values.get(k)}
        out.update({"OPENDMTQ_DB": self.default_sqlite(), "OPENDMTQ_STATE": os.path.join(self.data, "state"),
                    "OPENDMTQ_ROOT": self.root})
        return out

    def default_sqlite(self):
        return os.path.join(self.data, "state", "dmtq.db3")

    def secrets(self):
        return os.path.join(self.data, "secrets")

    def work(self):
        return os.path.join(self.data, "backups")

    def running(self):
        return self.up

    def stop(self):
        self.events.append("stop")
        self.up = False

    def start(self):
        self.events.append("start")
        self.up = True

    def restart(self):
        if self.up:
            self.events.append("restart")

    def migrate(self, environ, args):
        # The runner stood in for: a SQLite file at this release's schema where none is.
        from opendmtq_tools.data import settings as data_settings
        s = data_settings.parse_env(environ)
        self.events.append(f"migrate {s.path}")
        if self.migration_fails:
            return 1, "opendmtq: cannot prepare the database: the disk is full\n"
        if not os.path.exists(s.path):
            prepared(s.path)
        return 0, f"opendmtq: the database is at schema version {VERSION} now\n"

    def fetch(self, path, token=None):
        self.events.append(f"fetch {path} {token}")
        return self.answer

    def ok(self, msg):
        self.out.append(f"ok {msg}")

    def warn(self, msg):
        self.out.append(f"warn {msg}")

    def say(self, msg=""):
        self.out.append(msg)

    def rows(self, pairs):
        for label, value in pairs:
            self.out.append(f"{label}: {value[0] if isinstance(value, tuple) else value}")

    def die(self, msg):
        self.out.append(f"error {msg}")
        raise SystemExit(1)

    def said(self):
        return "\n".join(self.out)


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.place = Place(self.root)
        self.commands = db.Commands(self.place, db.InProcess())
        # No terminal: nothing is asked.
        patcher = mock.patch("sys.stdin", io.StringIO())
        patcher.start()
        self.addCleanup(patcher.stop)
        # The process's own settings never count here.
        cleared = mock.patch.dict(os.environ, {k: "" for k in db.PART_KEYS})
        cleared.start()
        self.addCleanup(cleared.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def run_command(self, fn, *args):
        """fn's exit status (a refusal's included)."""
        try:
            return fn(*args) or 0
        except SystemExit as e:
            return e.code

    def dump(self, path):
        """The canonical dump of a SQLite file, as `db dump` writes it."""
        out = os.path.join(self.root, f"dump-{len(os.listdir(self.root))}.jsonl")
        answer = db.step_dump({"OPENDMTQ_DB": path}, out)
        self.assertTrue(answer["ok"], answer)
        with open(out, encoding="utf-8") as f:
            return f.read()


# What the data layer answers for a database at an address where nothing listens (step_look's and step_test's form, as
# they answered against a closed port in tests/host/database.sh's run): drivers this PC may lack are not needed here.
NOTHING_THERE = {"ok": False, "why": "refused", "detail": "connecting to 192.168.1.20:3306: Connection refused",
                 "dialect": "mariadb", "shown": "mariadb://opendmtq@192.168.1.20:3306/opendmtq", "host": "192.168.1.20",
                 "port": 3306, "name": "opendmtq", "tls": "prefer", "ca": "", "cert": "", "key": "", "password_from": "",
                 "timeouts": [5, 5, 30], "version": ""}


class ShowTest(Case):
    def test_the_database_its_state_size_and_where_it_is_set(self):
        # CLI-200: SQLite's file, connected, its size with the plays and the players (the check account not one of
        # them), the schema's version, and Default.
        prepared(self.place.default_sqlite(), players=2, plays=3)
        con = sqlite3.connect(self.place.default_sqlite())
        con.execute("INSERT INTO Member (id, udid) VALUES (99, 'opendmtq-check')")
        con.commit()
        con.close()
        self.assertEqual(self.run_command(self.commands.show), 0)
        said = self.place.said()
        self.assertIn("Database: SQLite, a file on this PC", said)
        self.assertIn(f"Where: {self.place.default_sqlite()}", said)
        self.assertIn("State: Connected", said)
        self.assertRegex(said, r"Size: \d+ KB, 3 plays, 2 players")
        self.assertIn(f"Schema: version {VERSION}", said)
        self.assertIn("Set in: Default", said)

    def test_a_new_install_has_none_until_the_first_start(self):
        # CLI-200: no file yet is no failure: the first start makes it.
        self.assertEqual(self.run_command(self.commands.show), 0)
        self.assertIn("State: Made at the server's first start", self.place.said())

    def test_a_database_behind_this_release_is_being_prepared(self):
        # CLI-200: no OdqSchema yet (a file of 0.11.x before its first start on this release).
        con = sqlite3.connect(self.place.default_sqlite())
        con.execute("CREATE TABLE Member (id INTEGER)")
        con.close()
        self.assertEqual(self.run_command(self.commands.show), 0)
        self.assertIn("State: Being prepared for this version", self.place.said())

    def test_a_network_database_that_does_not_answer_says_why(self):
        # CLI-201: nothing at the address: the Database group's words, and exit 1.
        env.save(self.place.env_file, {"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"})
        commands = db.Commands(self.place, Fixed(look=dict(NOTHING_THERE, ok=True, state="down")))
        self.assertEqual(self.run_command(commands.show), 1)
        said = self.place.said()
        self.assertIn("Where: mariadb://opendmtq@192.168.1.20:3306/opendmtq", said)
        self.assertIn("Encryption: When the server offers it, its certificate not checked", said)
        self.assertIn("Time limits: connecting 5 s, waiting for a lock 5 s, a query 30 s", said)
        self.assertIn("State: Cannot connect: nothing answers at 192.168.1.20:3306", said)
        self.assertIn("Set in: .env", said)


class CountedTest(Case):
    def test_one_play_and_one_player(self):
        # DB-165: ./opendmtq db counts one and more: "1 play, 1 player" (before: "1 plays, 1 players").
        prepared(self.place.default_sqlite(), players=1, plays=1)
        self.assertEqual(self.run_command(self.commands.show), 0)
        self.assertRegex(self.place.said(), r"Size: \d+ KB, 1 play, 1 player\b")


class PasswordSourceTest(Case):
    def test_the_password_named_by_where_the_parts_read_it(self):
        # DB-162: .env names DATABASE_PASSWORD_FILE; Docker Compose's command line hands the file's line to its steps as
        # DATABASE_PASSWORD: the Password row names the file, which the server's parts read (before: DATABASE_PASSWORD).
        env.save(self.place.env_file, {"DATABASE_URL": "mariadb://opendmtq@192.168.1.20:3306/opendmtq",
                                       "DATABASE_PASSWORD_FILE": "/srv/opendmtq/data/secrets/database-password"})
        look = dict(NOTHING_THERE, ok=True, state="ok", password_from="env", version="12.3.3", why=None)
        commands = db.Commands(self.place, Fixed(look=look))
        self.assertEqual(self.run_command(commands.show), 0)
        self.assertIn("Password: from its file (DATABASE_PASSWORD_FILE)", self.place.said())
        # Set in .env alone, it is the variable.
        env.save(self.place.env_file, {"DATABASE_PASSWORD_FILE": "", "DATABASE_PASSWORD": "pw"})
        self.assertEqual(self.run_command(commands.show), 0)
        self.assertIn("Password: DATABASE_PASSWORD", self.place.said())


class TestTest(Case):
    def test_the_servers_own_and_one_that_does_not_answer(self):
        # CLI-201: the server's own SQLite file answers; an address where nothing listens is said in the page's words.
        prepared(self.place.default_sqlite())
        self.assertEqual(self.run_command(self.commands.test), 0)
        self.assertRegex(self.place.said(), r"ok SQLite [0-9.]+, \d+ KB: ")
        # Another database: this server's own look first (its database id), then the test there.
        commands = db.Commands(self.place, Stand(self.place, target=NOTHING_THERE))
        self.assertEqual(self.run_command(commands.test, "mariadb://opendmtq@192.168.1.20/opendmtq"), 1)
        self.assertIn("The database cannot be used: nothing answers at 192.168.1.20:3306", self.place.said())

    def test_another_database_by_its_versions_numbers_and_empty(self):
        # DB-155: as MariaDB 10.11 names itself to the driver, its version's numbers; a database that holds no data said
        # to be empty (before: 0 KB, or PostgreSQL's own catalogue's megabytes); one that holds data, its size.
        answer = dict(NOTHING_THERE, ok=True, why=None, version="5.5.5-10.11.19-MariaDB-ubu2204-log", ms=141, size=0,
                      has_data=False)
        commands = db.Commands(self.place, Stand(self.place, target=answer))
        self.assertEqual(self.run_command(commands.test, "mariadb://opendmtq@192.168.1.20/opendmtq"), 0)
        self.assertIn("The database answered in 141 ms: MariaDB 10.11.19, empty.", self.place.said())
        commands = db.Commands(self.place, Stand(self.place, target=dict(answer, size=3 << 20, has_data=True)))
        self.assertEqual(self.run_command(commands.test, "mariadb://opendmtq@192.168.1.20/opendmtq"), 0)
        self.assertIn("The database answered in 141 ms: MariaDB 10.11.19, 3.0 MB.", self.place.said())

    def test_this_servers_own_data_there_and_another_servers(self):
        # DB-167: another database's test tells this server's own data there (its database id: the database it runs on,
        # an earlier copy from a move) from another server's, as a move tells them: its size and "an earlier copy"
        # (before: "empty", or "It holds an OpenDMTQ server's data: a move there replaces it only with --replace" for a
        # copy that a move replaces without a question); another server's by what it holds and the way a move takes it;
        # a database another server runs on, in words, by the test and by a move (before: "no reason was given").
        prepared(self.place.default_sqlite(), players=2)
        con = sqlite3.connect(self.place.default_sqlite())
        con.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"mine-1\"', 1)")
        con.commit()
        con.close()
        url = "mariadb://opendmtq@192.168.1.20/opendmtq"
        answer = dict(NOTHING_THERE, ok=True, why=None, version="12.3.3-MariaDB-ubu2404-log", ms=9, size=3 << 20,
                      has_data=False, own=True, holds={"players": 2, "plays": 0, "accounts": 0, "webhooks": 0})
        runner = Stand(self.place, target=answer)
        commands = db.Commands(self.place, runner)
        self.assertEqual(self.run_command(commands.test, url), 0)
        said = self.place.said()
        self.assertIn("The database answered in 9 ms: MariaDB 12.3.3, 3.0 MB.", said)
        self.assertIn("It holds an earlier copy of this server's data.", said)
        # The test there was given this server's own database id.
        self.assertEqual(runner.seen["test"][1], "mine-1")
        # Another server's data, on a server with players of its own: a move replaces it, after a backup of it.
        runner.answers["target"] = dict(answer, own=False, has_data=True,
                                        holds={"players": 1, "plays": 5, "accounts": 0, "webhooks": 0})
        self.assertEqual(self.run_command(commands.test, url), 0)
        self.assertIn("It holds another OpenDMTQ server's data (1 player, 5 plays): a move there replaces it with "
                      "--replace, after a backup of it.", self.place.said())
        # Another server runs on it: the test and a move say so in words.
        runner.answers["target"] = dict(NOTHING_THERE, why="in_use", detail="")
        self.assertEqual(self.run_command(commands.test, url), 1)
        # It answered: why it cannot be used, never that it did not answer (DB-171).
        self.assertIn("The database cannot be used: another OpenDMTQ server is using it now", self.place.said())
        self.assertNotIn("did not answer", self.place.said())
        self.assertEqual(self.run_command(commands.move, url), 1)
        self.assertIn("The move stopped: another OpenDMTQ server is using it now. Nothing changed", self.place.said())

    def test_the_servers_own_database_by_its_address_and_another_with_a_lease(self):
        # CLI-268: a test or a move that names a database by its address hands the step this server's own look, and the
        # step tells by it whether that is the database the server runs on (whose worker's lease is its own): the same
        # server and database by another scheme is, another database is not, whatever data it holds (a server that took
        # this server's data as it is shares its id). Before: a move or a test there by the id alone took a running
        # server's database for this server's own.
        prepared(self.place.default_sqlite(), players=2)
        runner = Stand(self.place, target=dict(NOTHING_THERE, why="in_use", detail=""))
        commands = db.Commands(self.place, runner)
        url = "mariadb://opendmtq@192.168.1.20/opendmtq"
        self.assertEqual(self.run_command(commands.test, url), 1)
        self.assertEqual(runner.seen["test"][2]["dialect"], "sqlite")
        self.assertEqual(self.run_command(commands.move, url), 1)
        self.assertEqual(runner.seen["test"][2]["dialect"], "sqlite")
        # The step: the look's database by its address (here), another, and the server's own settings (True).
        _, data_move, _, _ = db._layer()
        seen = []
        own = {"dialect": "mariadb", "host": "192.168.1.20", "port": 3306, "name": "opendmtq", "schema_name": None}
        with mock.patch.object(data_move, "check_target",
                               lambda s, own_id=None, here=False, **kw: seen.append((s.name, own_id, here)) or {"ok": False}):
            db.step_test({"DATABASE_URL": "mysql://opendmtq@192.168.1.20/opendmtq"}, "id-1", own)
            db.step_test({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/odq_other"}, "id-1", own)
            db.step_test({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/odq_other"}, None, True)
            db.step_test({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/odq_other"}, "id-1")
        self.assertEqual(seen, [("opendmtq", "id-1", True), ("odq_other", "id-1", False), ("odq_other", None, True),
                                ("odq_other", "id-1", False)])

    def test_an_address_that_names_nothing(self):
        # CLI-201: the parser's own sentence (url_scheme).
        self.assertEqual(self.run_command(self.commands.test, "oracle://x@y/z"), 1)
        self.assertIn("The database cannot be used: DATABASE_URL names no database this server works with",
                      self.place.said())


class MoveTest(Case):
    def test_a_move_copies_every_row_switches_and_restarts(self):
        # CLI-202: from the server's own file to another: stopped, prepared, copied, both dumps the same, .env names
        # the new one, started again; the old file stays as it was.
        prepared(self.place.default_sqlite(), players=3, plays=5)
        before = self.dump(self.place.default_sqlite())
        self.place.up = True
        other = os.path.join(self.root, "other.db3")
        self.assertEqual(self.run_command(self.commands.move, f"sqlite://{other}"), 0, self.place.said())
        self.assertEqual(self.place.events, ["stop", f"migrate {other}", "start"])
        self.assertEqual(self.place.values()["DATABASE_URL"], f"sqlite://{other}")
        self.assertEqual(self.dump(other), before)
        self.assertEqual(self.dump(self.place.default_sqlite()), before)
        said = self.place.said()
        self.assertIn("the two databases hold the same", said)
        self.assertIn(f"ok The server now keeps its data in {other}. The data in {self.place.default_sqlite()} stays as "
                      "it was.", said)

    def test_back_to_the_own_file_keeps_the_one_that_was_there(self):
        # CLI-203: sqlite: alone is this install's own file: DATABASE_URL and every password line out of .env, the file
        # that was there kept aside, never written over.
        other = os.path.join(self.root, "other.db3")
        prepared(other, players=2)
        prepared(self.place.default_sqlite(), players=7)
        env.save(self.place.env_file, {"DATABASE_URL": f"sqlite://{other}", "DATABASE_PASSWORD": "old",
                                       "PUBLIC_HOST": "192.168.1.10:8791"})
        self.assertEqual(self.run_command(self.commands.move, "sqlite:"), 0, self.place.said())
        values = self.place.values()
        self.assertNotIn("DATABASE_URL", values)
        self.assertNotIn("DATABASE_PASSWORD", values)
        self.assertEqual(values["PUBLIC_HOST"], "192.168.1.10:8791")
        self.assertEqual(self.dump(self.place.default_sqlite()), self.dump(other))
        kept = [n for n in os.listdir(os.path.join(self.data(), "state")) if ".before-move-" in n]
        self.assertEqual(len(kept), 1, kept)
        con = sqlite3.connect(os.path.join(self.data(), "state", kept[0]))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM Member").fetchone()[0], 7)
        con.close()
        self.assertIn("The file that was there is kept as", self.place.said())

    def data(self):
        return self.place.data

    def test_a_move_that_stops_changes_nothing(self):
        # CLI-204: the new database cannot be prepared: .env as it was, the file that was there back in its place, the
        # new one gone, and the server up again on the old database.
        other = os.path.join(self.root, "other.db3")
        prepared(other, players=2)
        prepared(self.place.default_sqlite(), players=7)
        env.save(self.place.env_file, {"DATABASE_URL": f"sqlite://{other}"})
        before = read(self.place.env_file)
        self.place.up = True
        self.place.migration_fails = True
        self.assertEqual(self.run_command(self.commands.move, "sqlite:"), 1)
        self.assertIn(f"The move stopped: the new database could not be prepared: cannot prepare the database: the disk "
                      f"is full. Nothing changed: the server keeps its data in {other}.", self.place.said())
        self.assertEqual(read(self.place.env_file), before)
        self.assertEqual(os.listdir(os.path.join(self.data(), "state")), ["dmtq.db3"])
        con = sqlite3.connect(self.place.default_sqlite())
        self.assertEqual(con.execute("SELECT COUNT(*) FROM Member").fetchone()[0], 7)
        con.close()
        self.assertEqual(self.place.events[0], "stop")
        self.assertEqual(self.place.events[-1], "start")

    def test_a_target_that_does_not_answer_stops_before_the_server_does(self):
        # CLI-204: tested first: nothing stopped, nothing written.
        prepared(self.place.default_sqlite())
        self.place.up = True
        commands = db.Commands(self.place, Stand(self.place, target=NOTHING_THERE))
        self.assertEqual(self.run_command(commands.move, "mariadb://opendmtq@192.168.1.20/opendmtq"), 1)
        self.assertIn("The move stopped: nothing answers at 192.168.1.20:3306. Nothing changed: the server keeps its data "
                      f"in {self.place.default_sqlite()}.", self.place.said())
        self.assertEqual(self.place.events, [])
        self.assertFalse(os.path.exists(self.place.env_file))

    def test_the_same_database_is_said_and_nothing_done(self):
        # CLI-204: a move to where the data is already is said in words, and nothing done: what was asked for is so
        # already, as `host` with the address in use says it (before: an error, exit 1, for a request already met).
        prepared(self.place.default_sqlite())
        before = self.dump(self.place.default_sqlite())
        self.assertEqual(self.run_command(self.commands.move, f"sqlite://{self.place.default_sqlite()}"), 0)
        self.assertIn(f"ok The server keeps its data in {self.place.default_sqlite()} already.", self.place.said())
        self.assertEqual(self.place.events, [])
        self.assertEqual(self.dump(self.place.default_sqlite()), before)

    def test_a_server_with_no_data_yet_chooses_its_database(self):
        # CLI-221: before the first start (no SQLite file yet) nothing is copied: the new database tested, prepared now,
        # and named in .env; the first start finds it ready (the first setup's choice).
        other = os.path.join(self.root, "chosen.db3")
        self.assertEqual(self.run_command(self.commands.move, f"sqlite://{other}"), 0, self.place.said())
        self.assertEqual(self.place.events, [f"migrate {other}"])
        self.assertEqual(self.place.values()["DATABASE_URL"], f"sqlite://{other}")
        self.assertIn(f"ok The server keeps its data in {other}.", self.place.said())
        self.assertFalse(os.path.exists(self.place.default_sqlite()))

    def test_another_servers_data_needs_replace_and_long_values_stop_it(self):
        # CLI-205, CLI-206: a target that holds another OpenDMTQ server's data is replaced only with --replace (a backup of
        # it made first, DB-159), on a server with data of its own never used as it is; a value longer than the target
        # takes stops the move before the server stops, the rows named.
        prepared(self.place.default_sqlite(), players=2)
        runner = Stand(self.place, target={"ok": True, "dialect": "mariadb", "has_data": True, "shown": "x", "host": "h",
                                           "port": 3306, "name": "n", "version": "10.11.19", "ms": 3,
                                           "holds": {"players": 6, "plays": 9, "accounts": 1, "webhooks": 0}},
                       check={"ok": True, "too_long": [], "bad_value": [], "not_utf8": 0})
        commands = db.Commands(self.place, runner)
        self.assertEqual(self.run_command(commands.move, "mariadb://opendmtq@h/n"), 1)
        self.assertIn("That database holds another OpenDMTQ server's data (6 players, 9 plays). To replace it with this "
                      "server's, a backup of it made first: ./opendmtq db move mariadb://opendmtq@h/n --replace",
                      self.place.said())
        self.assertEqual(self.run_command(commands.move, "mariadb://opendmtq@h/n", None, False, True), 1)
        self.assertIn("Nothing changed: only a server with no players, plays, accounts or webhooks of its own takes another "
                      "server's data as it is", self.place.said())
        runner.answers["check"] = {"ok": True, "too_long": [["SiteUser", "name", "ab", "x" * 40]], "bad_value": [],
                                   "not_utf8": 0}
        self.assertEqual(self.run_command(commands.move, "mariadb://opendmtq@h/n", None, True), 1)
        self.assertIn("The move stopped: 1 values are longer than the new database takes (SiteUser: SiteUser ab: name",
                      self.place.said())
        self.assertEqual(self.place.events, [])

    def test_a_new_server_uses_or_replaces_the_data_there(self):
        # DB-158, DB-159: a server with no data yet (before its first start: the first setup's choice) whose database
        # holds another OpenDMTQ server's data: both ways named by what they do; --use-data takes that data as it is
        # (prepared, named in .env, nothing copied or backed up); --replace keeps it in a backup beside this server's
        # first, then copies this server's own there (before: --replace kept and used the data there, its words saying
        # it would replace it; a replace elsewhere kept no copy).
        url = "mariadb://opendmtq@192.168.1.20/opendmtq"
        target = {"ok": True, "dialect": "mariadb", "has_data": True, "shown": "mariadb://opendmtq@192.168.1.20:3306/opendmtq",
                  "host": "192.168.1.20", "port": 3306, "name": "opendmtq", "version": "12.3.3", "ms": 3,
                  "holds": {"players": 6, "plays": 6, "accounts": 1, "webhooks": 0}}

        def snapshot(env_, path):
            # The other server's data as a backup's database, where the step is asked to write it.
            prepared(path, players=6)
            return {"ok": True, "rows": {"Member": 6}}

        runner = Stand(self.place, target=target, snapshot=snapshot, check={"ok": True, "too_long": [], "bad_value": [],
                                                                            "not_utf8": 0},
                       copy={"ok": True, "rows": {"Member": 0}}, **{"forget-place": {"ok": True, "forgot": 2}})
        commands = db.Commands(self.place, runner)
        self.assertEqual(self.run_command(commands.move, url), 1)
        self.assertIn("That database holds another OpenDMTQ server's data (6 players, 6 plays). To use that data: "
                      f"./opendmtq db move {url} --use-data; to replace it with this server's, a backup of it made first: "
                      f"./opendmtq db move {url} --replace", self.place.said())
        self.assertFalse(os.path.exists(self.place.env_file))
        self.assertEqual(self.run_command(commands.move, url, None, True, True), 1)
        self.assertIn("--replace and --use-data do opposite things", self.place.said())
        # Used as it is.
        self.assertEqual(self.run_command(commands.move, url, None, False, True), 0, self.place.said())
        self.assertEqual(self.place.values()["DATABASE_URL"], url)
        self.assertNotIn("copy", runner.seen)
        self.assertNotIn("snapshot", runner.seen)
        # Where the other server ran is taken out there, so that this server's first start notes no move from its
        # address (DB-172).
        self.assertIn("forget-place", runner.seen)
        self.assertIn("ok The server now uses the data in mariadb://opendmtq@192.168.1.20:3306/opendmtq: 6 players, 6 "
                      "plays.", self.place.said())
        self.assertFalse(os.path.exists(self.place.default_sqlite()))
        # Replaced: this server's own file made first (as its first start makes it), the data there backed up, then the
        # copy.
        os.remove(self.place.env_file)
        self.place.events.clear()
        os.makedirs(self.place.work(), exist_ok=True)
        self.assertEqual(self.run_command(commands.move, url, None, True), 0, self.place.said())
        self.assertEqual(self.place.events[0], f"migrate {self.place.default_sqlite()}")
        kept = [n for n in os.listdir(self.place.work()) if n.endswith("-before-replace.tar.gz")]
        self.assertEqual(len(kept), 1, os.listdir(self.place.work()))
        self.assertIn(f"The data that was there is in the backup {os.path.join(self.place.work(), kept[0])}.",
                      self.place.said())
        import tarfile
        with tarfile.open(os.path.join(self.place.work(), kept[0])) as tar:
            tar.extract("dmtq.db3", self.root)
        con = sqlite3.connect(os.path.join(self.root, "dmtq.db3"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM Member").fetchone()[0], 6)
        con.close()
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.place.work(), kept[0])).st_mode), 0o600)
        self.assertEqual(sorted(n for n in os.listdir(self.place.work()) if not n.endswith(".tar.gz")), [])
        self.assertEqual(self.place.values()["DATABASE_URL"], url)

    def test_an_older_releases_database_is_prepared_first(self):
        # DB-160: a dmtq.db3 an older release left: brought to this release's schema first, as the server's own start
        # does, then moved (before: "it is not prepared for this version yet: ./opendmtq db migrate prepares it").
        prepared(self.place.default_sqlite(), players=3)
        con = sqlite3.connect(self.place.default_sqlite())
        con.execute("UPDATE OdqSchema SET version = 0")
        con.commit()
        con.close()
        real = self.place.migrate

        def migrate(environ, args):
            # The runner's upgrade of the older file, stood in for: its version brought to this release's.
            out = real(environ, args)
            if environ.get("OPENDMTQ_DB") == self.place.default_sqlite() and not environ.get("DATABASE_URL"):
                c = sqlite3.connect(self.place.default_sqlite())
                c.execute("UPDATE OdqSchema SET version = ?", (data_schema.Schema.load().version,))
                c.commit()
                c.close()
            return out

        other = os.path.join(self.root, "other.db3")
        with mock.patch.object(self.place, "migrate", migrate):
            self.assertEqual(self.run_command(self.commands.move, f"sqlite://{other}"), 0, self.place.said())
        self.assertIn("Preparing this server's database for this version", self.place.said())
        self.assertEqual(self.place.events[0], f"migrate {self.place.default_sqlite()}")
        self.assertEqual(self.place.values()["DATABASE_URL"], f"sqlite://{other}")
        con = sqlite3.connect(other)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM Member").fetchone()[0], 3)
        con.close()

    def test_the_copy_that_differs_stops_it(self):
        # CLI-204: the two dumps not the same: the table named, nothing changed.
        prepared(self.place.default_sqlite())
        runner = Stand(self.place, target={"ok": True, "dialect": "pgsql", "has_data": False, "shown": "postgres://x@h:5432/n",
                                           "host": "h", "port": 5432, "name": "n", "version": "19.0", "ms": 3},
                       check={"ok": True, "too_long": [], "bad_value": [], "not_utf8": 0},
                       copy={"ok": False, "why": "differ", "table": "PlayLog", "detail": "5 rows against 4"})
        commands = db.Commands(self.place, runner)
        self.assertEqual(self.run_command(commands.move, "postgres://x@h/n"), 1)
        self.assertIn("The move stopped: after the copy the two databases do not hold the same (PlayLog). Nothing changed",
                      self.place.said())
        self.assertFalse(os.path.exists(self.place.env_file))

    def test_the_password_file_is_named_and_a_typed_one_kept_apart(self):
        # CLI-208, DB-161: --password-file: the steps get the password itself, and at the switch it is kept in
        # data/secrets/database-password as a typed one is, which .env names, never the password: a file in a home folder
        # would not come with data/ and .env to another PC (before: .env named it where it was). A password typed at the
        # terminal goes there too, readable by its owner only.
        prepared(self.place.default_sqlite())
        secret = os.path.join(self.root, "pw.txt")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("s3cret-word\nignored\n")
        runner = Stand(self.place, target={"ok": True, "dialect": "pgsql", "has_data": False, "shown": "postgres://x@h:5432/n",
                                           "host": "h", "port": 5432, "name": "n", "version": "19.0", "ms": 3},
                       check={"ok": True, "too_long": [], "bad_value": [], "not_utf8": 0},
                       copy={"ok": True, "rows": {"Member": 1}})
        commands = db.Commands(self.place, runner)
        self.assertEqual(self.run_command(commands.move, "postgres://x@h/n", secret), 0, self.place.said())
        self.assertEqual(runner.seen["test"][0]["DATABASE_PASSWORD"], "s3cret-word")
        text = read(self.place.env_file)
        kept = os.path.join(self.place.data, "secrets", "database-password")
        # Named from the install's folder: data/ and .env taken to another folder or PC keep naming it (DB-174; before,
        # .env named this folder's absolute path, and a copy elsewhere stopped: "cannot read the password's file").
        self.assertIn("DATABASE_PASSWORD_FILE=data/secrets/database-password\n", text)
        self.assertEqual(read(kept), "s3cret-word\n")
        self.assertNotIn(secret, text)
        self.assertNotIn("s3cret-word", text)
        # Typed: asked on a terminal, kept apart.
        os.remove(self.place.env_file)
        with mock.patch.object(db, "ask_password", return_value="typed-word"):
            self.assertEqual(self.run_command(commands.move, "postgres://x@h/n"), 0, self.place.said())
        kept = os.path.join(self.place.data, "secrets", "database-password")
        self.assertEqual(read(kept), "typed-word\n")
        self.assertEqual(stat.S_IMODE(os.stat(kept).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(kept)).st_mode), 0o700)
        self.assertEqual(self.place.values()["DATABASE_PASSWORD_FILE"], "data/secrets/database-password")
        self.assertNotIn("typed-word", read(self.place.env_file))
        # data/ and .env copied to an install in another folder: the data layer reads the password there (DB-174).
        other = os.path.join(self.root, "elsewhere")
        shutil.copytree(self.place.data, os.path.join(other, "data"))
        shutil.copy(self.place.env_file, os.path.join(other, ".env"))
        moved = Place(other)
        _, _, _, data_settings = db._layer()
        self.assertEqual(data_settings.parse_env(moved.environ()).password, "typed-word")


class Stand:
    """A runner whose steps answer what a test gives (a network database this PC has none of), the rest on SQLite."""

    def __init__(self, place, **answers):
        self.place = place
        self.answers = answers
        self.seen = {}

    def run(self, step, *args):
        self.seen[step] = args
        if step == "look":
            return db.step_look(*args)
        key = {"test": "target", "check": "check", "copy": "copy"}.get(step, step)
        answer = self.answers[key]
        # An answer made at the call: a step that writes a file where it is asked to (a snapshot).
        return answer(*args) if callable(answer) else answer


class Fixed:
    """A runner whose steps answer what a test gives them, whatever they are asked."""

    def __init__(self, **answers):
        self.answers = answers

    def run(self, step, *args):
        return self.answers[step]


class SetTest(Case):
    def test_the_same_database_reached_another_way(self):
        # CLI-207: another database is refused (that is a move); the same one with new options is tested, written to
        # .env, and a running server started again.
        prepared(self.place.default_sqlite())
        env.save(self.place.env_file, {"DATABASE_URL": "postgres://x@h:5432/n"})
        look = {"ok": True, "state": "ok", "dialect": "pgsql", "shown": "postgres://x@h:5432/n", "host": "h", "port": 5432,
                "name": "n", "schema_name": "", "version": "19.0"}
        runner = Stand(self.place, target=dict(look, tls="verify", has_data=True, ms=2, shown="postgres://x@h:5432/n"))
        runner.run = lambda step, *args: look if step == "look" else Stand.run(runner, step, *args)
        commands = db.Commands(self.place, runner)
        self.place.up = True
        self.assertEqual(self.run_command(commands.set, "postgres://x@h:5432/n?tls=verify&ca=/etc/ca.pem"), 0,
                         self.place.said())
        self.assertEqual(self.place.values()["DATABASE_URL"], "postgres://x@h:5432/n?tls=verify&ca=/etc/ca.pem")
        self.assertEqual(self.place.events, ["restart"])
        self.assertIn("The server reaches postgres://x@h:5432/n with the new settings (encryption: on, its certificate "
                      "checked).", self.place.said())
        runner.answers["target"] = dict(runner.answers["target"], host="other")
        self.assertEqual(self.run_command(commands.set, "postgres://x@other/n"), 1)
        self.assertIn("is another database than the server's: ./opendmtq db move postgres://x@other/n moves the data there",
                      self.place.said())
        # CLI-276: the same database by another name (the test found it so): the server's own, reached another way (before:
        # "another database", and `db move` said the data was there already: no way from one name to the other). One whose
        # server has a new address, the one in .env silent: only with --new-address, as nothing there tells it from an
        # earlier copy a move left; without it, what it holds is said and nothing changes. Never while the one in .env
        # answers, nor where there is no data.
        env.save(self.place.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        runner.answers["target"] = dict(look, host="db.lan", shown="postgres://x@db.lan:5432/n", tls="prefer", here=True)
        self.assertEqual(self.run_command(commands.set, "postgres://x@db.lan/n"), 0, self.place.said())
        self.assertEqual(self.place.values()["DATABASE_URL"], "postgres://x@db.lan/n")
        # The test is given the server's own settings, as a change of how the database is reached.
        self.assertEqual(runner.seen["test"][4:], (dict(self.place.environ(), DATABASE_URL="postgres://x@h:5432/n?tls=verify&"
                                                        "ca=/etc/ca.pem"), True))
        holds = {"players": 15, "plays": 1, "accounts": 2, "webhooks": 0}
        at = env.load(self.place.env_file)["DATABASE_URL"]
        for state, held, new_address, code in (("down", holds, False, 1), ("down", {}, True, 1), ("ok", holds, True, 1),
                                               ("down", holds, True, 0)):
            seen = dict(look, state=state, ok=True, host="db.lan")
            runner.run = lambda step, *args, seen=seen: seen if step == "look" else Stand.run(runner, step, *args)
            runner.answers["target"] = dict(look, host="10.0.0.9", shown="postgres://x@10.0.0.9:5432/n", tls="prefer",
                                            here=False, holds=held)
            self.assertEqual(self.run_command(commands.set, "postgres://x@10.0.0.9/n", None, new_address), code,
                             (state, held, new_address, self.place.said()))
            self.assertEqual(self.place.values()["DATABASE_URL"], at if code else "postgres://x@10.0.0.9/n")
            if state == "down" and held and not new_address:
                self.assertIn("the database in .env does not answer, and postgres://x@10.0.0.9:5432/n holds a server's data "
                              "(15 players, 1 play). Where that is the same database at a new address: ./opendmtq db set "
                              "postgres://x@10.0.0.9/n --new-address", self.place.said())
        self.assertIn("It holds 15 players, 1 play.", self.place.said())


class DumpTest(Case):
    def test_the_dump_is_the_same_for_the_same_data(self):
        # CLI-209: every table in its key's order, one JSON line a row: two files holding the same rows dump alike.
        prepared(self.place.default_sqlite(), players=4, plays=6)
        target = os.path.join(self.root, "out", "dump.jsonl")
        os.makedirs(os.path.dirname(target))
        os.makedirs(self.place.work())
        self.assertEqual(self.run_command(self.commands.dump, target), 0, self.place.said())
        with open(target, encoding="utf-8") as f:
            lines = f.read().splitlines()
        # The second form: the server's secrets in it by their digests alone (DB-157).
        self.assertEqual(json.loads(lines[0]), {"opendmtq-dump": 2, "schema": VERSION})
        self.assertIn({"table": "Member", "columns": ["rowid", "id", "nickname", "guid", "puid", "udid", "code",
                                                      "slot_item1", "slot_item2", "slot_item3", "slot_item4", "joined_at"]},
                      [json.loads(line) for line in lines if line.startswith("{")])
        self.assertIn(f"lines in {target}", self.place.said())
        # Nothing of the step's own left beside the backups.
        self.assertEqual(os.listdir(self.place.work()), [])


class SettingsTest(Case):
    def test_each_setting_its_value_and_where_it_comes_from(self):
        # CLI-210: a secret as set or not, an address without its password, .env's, the environment's, the database's
        # (these pages), the defaults.
        prepared(self.place.default_sqlite())
        env.save(self.place.env_file, {"DATABASE_URL": f"sqlite://{self.place.default_sqlite()}", "ADMIN_PASSWORD": "pw-of-the-owner"})
        self.assertEqual(self.run_command(self.commands.setting_change, "metrics_from", "token"), 0, self.place.said())
        with mock.patch.dict(os.environ, {"LOG_LEVEL": "debug"}):
            self.assertEqual(self.run_command(self.commands.settings_show), 0)
        said = self.place.said()
        self.assertIn(f"DATABASE_URL: sqlite://{self.place.default_sqlite()}  (.env)", said)
        self.assertIn("ADMIN_PASSWORD: set  (.env)", said)
        self.assertNotIn("pw-of-the-owner", said)
        self.assertIn("METRICS_FROM: token  (these pages)", said)
        self.assertIn("LOG_LEVEL: debug  (Environment)", said)
        self.assertIn("METRICS: on  (Default)", said)
        self.assertIn("CACHE_URL: (none)  (Default)", said)
        con = sqlite3.connect(self.place.default_sqlite())
        self.assertEqual(con.execute("SELECT value FROM ServerState WHERE name = 'METRICS_FROM'").fetchone()[0], '"token"')
        con.close()

    def test_what_settings_set_refuses_and_unset(self):
        # CLI-210: a value it does not take, a connection setting (its own command named), one .env sets, a name that
        # is none; unset takes the database's row out.
        prepared(self.place.default_sqlite())
        self.assertEqual(self.run_command(self.commands.setting_change, "METRICS", "sometimes"), 1)
        self.assertIn("METRICS takes on, off", self.place.said())
        self.assertEqual(self.run_command(self.commands.setting_change, "DATABASE_URL", "x"), 1)
        self.assertIn("DATABASE_URL is a connection setting, kept in .env: ./opendmtq db move (another database) or db set "
                      "(the same one) changes it", self.place.said())
        self.assertEqual(self.run_command(self.commands.setting_change, "LISTEN_PORT", "1"), 1)
        self.assertIn("./opendmtq port changes it", self.place.said())
        env.save(self.place.env_file, {"LOG_FORMAT": "json"})
        self.assertEqual(self.run_command(self.commands.setting_change, "LOG_FORMAT", "text"), 1)
        self.assertIn("LOG_FORMAT is set in .env, which counts over what these pages keep", self.place.said())
        self.assertEqual(self.run_command(self.commands.setting_change, "COLOUR", "x"), 1)
        self.assertIn("no setting is called COLOUR", self.place.said())
        self.assertEqual(self.run_command(self.commands.setting_change, "METRICS", "OFF"), 0)
        self.assertEqual(self.run_command(self.commands.setting_change, "METRICS", None), 0)
        self.assertIn("ok METRICS is back to its default, on", self.place.said())
        con = sqlite3.connect(self.place.default_sqlite())
        self.assertIsNone(con.execute("SELECT value FROM ServerState WHERE name = 'METRICS'").fetchone())
        con.close()


class FakeCache:
    """The cache module of the data layer as its commands use it (tools/opendmtq_tools/data/cache.py), standing in for a
    store this PC has none of."""

    class CacheSettingsError(ValueError):
        def __init__(self, why, message=""):
            super().__init__(message or why)
            self.why = why

    class Settings:
        def __init__(self, url):
            self.kind = "redis" if url else "none"
            self.host, self.port, self.db, self.prefix, self.tls = "cachebox", 6379, 0, "opendmtq:", "off"
            self.ca = self.cert = self.user = self.password_from = ""

        def shown(self):
            return "redis://cachebox:6379/0" if self.kind != "none" else ""

    def __init__(self, answers=True):
        self.answers = answers
        self.emptied = 0

    def parse_env(self, env_values):
        url = env_values.get("CACHE_URL", "")
        if url and not url.startswith(("redis://", "rediss://")):
            raise self.CacheSettingsError("url_scheme", "CACHE_URL names no cache this server works with")
        return self.Settings(url)

    def test(self, s):
        if not self.answers:
            # As the real module answers a store that refuses the connection (its reason, and redis-py's words).
            return {"ok": False, "why": "refused", "detail": "Error 111 connecting to cachebox:6379. Connection refused."}
        return {"ok": True, "ms": 0.4, "server": "valkey", "version": "8.1.12", "memory": 1 << 20, "max_memory": 0}

    def Cache(self, s):  # noqa: N802 - the module's class
        fake = self

        class One:
            def info(self):
                return {"server": "valkey", "version": "8.1.12", "memory": 2 << 20, "max_memory": 64 << 20, "keys": 12}

            def empty(self):
                fake.emptied += 1
                return 12

            def why(self):
                return ""

            def close(self):
                pass
        return One()


class CacheTest(Case):
    def test_none_a_store_used_left_and_emptied(self):
        # CLI-211: none; use (tested first, into .env, a running server started again); its figures; emptied; off.
        fake = FakeCache()
        with mock.patch.object(db, "_cache_layer", return_value=fake):
            self.assertEqual(self.run_command(self.commands.cache_show), 0)
            self.assertIn("Cache: Not used", self.place.said())
            self.place.up = True
            self.assertEqual(self.run_command(self.commands.cache_use, "redis://cachebox:6379/0"), 0, self.place.said())
            self.assertEqual(self.place.values()["CACHE_URL"], "redis://cachebox:6379/0")
            self.assertEqual(self.place.events, ["restart"])
            self.assertEqual(self.run_command(self.commands.cache_show), 0)
            said = self.place.said()
            self.assertIn("Cache: Valkey 8.1.12", said)
            self.assertIn("Memory: 2.0 MB of 64.0 MB", said)
            self.assertIn("Keys: 12", said)
            self.assertEqual(self.run_command(self.commands.cache_empty), 0)
            self.assertIn("ok The cache is empty. 12 keys went.", self.place.said())
            self.assertEqual(self.run_command(self.commands.cache_off), 0)
            self.assertNotIn("CACHE_URL", self.place.values())
            self.assertIn("ok The server no longer uses a cache.", self.place.said())

    def test_a_password_file_is_kept_in_data_secrets(self):
        # DB-161: cache use --password-file keeps the password in data/secrets/cache-password, which .env names (before:
        # .env named the file where it was, a home folder that does not come with data/ and .env to another PC).
        secret = os.path.join(self.root, "cache-pw.txt")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("cache-word\n")
        with mock.patch.object(db, "_cache_layer", return_value=FakeCache()):
            self.assertEqual(self.run_command(self.commands.cache_use, "redis://cachebox:6379/0", secret), 0,
                             self.place.said())
        kept = os.path.join(self.place.data, "secrets", "cache-password")
        # From the install's folder, as the database's (DB-174).
        self.assertEqual(self.place.values()["CACHE_PASSWORD_FILE"], "data/secrets/cache-password")
        self.assertEqual(read(kept), "cache-word\n")
        self.assertEqual(stat.S_IMODE(os.stat(kept).st_mode), 0o600)
        self.assertNotIn("cache-word", read(self.place.env_file))

    def test_a_store_that_does_not_answer_changes_nothing(self):
        # CLI-211: the test's words, .env untouched.
        with mock.patch.object(db, "_cache_layer", return_value=FakeCache(answers=False)):
            self.assertEqual(self.run_command(self.commands.cache_use, "redis://cachebox:6379/0"), 1)
            # The Cache group's words for the store's refusal, the address its settings name.
            self.assertIn("Nothing changed: the cache did not answer: nothing answers at cachebox:6379", self.place.said())
            self.assertFalse(os.path.exists(self.place.env_file))
            self.assertEqual(self.run_command(self.commands.cache_test, "memcached://x"), 1)
            self.assertIn("The cache did not answer: CACHE_URL names no cache this server works with", self.place.said())

    def test_tools_without_the_cache_are_said(self):
        # CLI-211: an image older than this command line.
        with mock.patch.object(db, "_cache_layer", return_value=None):
            self.assertEqual(self.run_command(self.commands.cache_show), 1)
            self.assertIn("these tools have no cache", self.place.said())


class MetricsTest(Case):
    def test_the_figures_and_a_scrape_for_them(self):
        # CLI-212: the figures from this PC, then a scrape at the address phones use; off and token said in words.
        env.save(self.place.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        self.assertEqual(self.run_command(self.commands.metrics), 0)
        said = self.place.said()
        self.assertIn("opendmtq_uptime_seconds 5", said)
        self.assertIn('      - targets: ["192.168.1.10:8791"]', said)
        self.place.answer = (404, "")
        self.assertEqual(self.run_command(self.commands.metrics), 1)
        self.assertIn("the figures are off: ./opendmtq settings set METRICS on turns them on", self.place.said())
        self.place.answer = (401, "")
        token = os.path.join(self.root, "token")
        with open(token, "w", encoding="utf-8") as f:
            f.write("odq_made_up_token\n")
        self.assertEqual(self.run_command(self.commands.metrics, token), 1)
        self.assertIn("fetch /opendmtq/metrics odq_made_up_token", self.place.events)


class WordsTest(unittest.TestCase):
    def test_every_reason_the_layers_give_has_its_words(self):
        # CLI-215: each reason of DbError.why and check_target's why (both layers') said in words of its own, never the
        # reason's name.
        where = {"address": "192.168.1.20:3306", "host": "dbhost", "name": "opendmtq", "seconds": 5, "dialect": "mysql",
                 "kind": "MySQL", "version": "8.0.36", "v": 7}
        for why in ("refused", "name", "timeout", "login", "login_cert", "no_database", "no_access", "privileges", "public",
                    "certificate", "tls_needed", "no_tls", "no_schema", "old", "other_data", "newer", "read_only", "driver",
                    "ca", "client_cert", "client_cert_refused", "client_cert_needed", "password_file", "key_password_file"):
            words = db.why_words(why, "", where)
            # Words of their own: never the reason's code, nor the fallback for none given.
            self.assertNotIn(why if "_" in why else f" {why} ".upper(), f" {words} ", why)
            self.assertNotEqual(words, "no reason was given", why)
            self.assertTrue(words[0].islower(), (why, words))
        self.assertEqual(db.why_words("old", "", where), "the oldest version this server works with is MySQL 8.4; that "
                                                         "one is MySQL 8.0.36")
        self.assertEqual(db.why_words("newer", "", where), "it was prepared by a newer OpenDMTQ (version 7)")
        self.assertEqual(db.why_words("other", "Lost connection", where), "Lost connection")

    def test_a_servers_version_is_said_by_its_numbers(self):
        # CLI-215: as the servers name themselves to the drivers (read from MariaDB 10.11 through PyMySQL, MySQL 8.4,
        # PostgreSQL 19 from Debian's packages), the numbers people know them by.
        self.assertEqual(db.version_words("5.5.5-10.11.19-MariaDB-ubu2204-log"), "10.11.19")
        self.assertEqual(db.version_words("10.11.19-MariaDB-ubu2204-log"), "10.11.19")
        self.assertEqual(db.version_words("8.4.13"), "8.4.13")
        self.assertEqual(db.version_words("19.0 (Debian 19.0-2.pgdg13+1)"), "19.0")
        self.assertEqual(db.kind_words({"dialect": "mariadb", "version": "5.5.5-10.11.19-MariaDB-ubu2204-log"}),
                         "MariaDB 10.11.19")

    def test_a_certificate_is_said_by_its_subject_end_and_fingerprint(self):
        # CLI-216: a made-up authority's certificate, as the Database group shows one in use; a key in its place is said.
        tmp = tempfile.mkdtemp()
        try:
            cert, key = os.path.join(tmp, "ca.pem"), os.path.join(tmp, "ca.key")
            made = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                                   "-days", "30", "-subj", "/CN=Home Test CA/O=Made Up"], capture_output=True)
            if made.returncode != 0:
                self.skipTest("no openssl on this PC to make a certificate")
            words = db.certificate_words(cert)
            self.assertIn("CN=Home Test CA, O=Made Up", words)
            self.assertRegex(words, r"ends \d{4}-\d{2}-\d{2}, SHA-256 ([0-9A-F]{2}:){31}[0-9A-F]{2}$")
            self.assertEqual(db.certificate_words(key), f"{key}: holds no certificate")
            self.assertIn("cannot be read", db.certificate_words(os.path.join(tmp, "none.pem")))
        finally:
            for name in os.listdir(tmp):
                os.remove(os.path.join(tmp, name))
            os.rmdir(tmp)


class StatusTest(unittest.TestCase):
    def test_status_names_the_database_without_its_password(self):
        # CLI-224: Docker Compose's status says where the data is from the settings alone: SQLite's file, or the
        # address without the password and the options.
        self.assertEqual(app.database_line({}), "SQLite, a file on this PC (data/state/dmtq.db3)")
        self.assertEqual(app.database_line({"DATABASE_URL": "mariadb://odq:s3cret@192.168.1.20:3306/opendmtq?tls=verify"}),
                         "mariadb://odq@192.168.1.20:3306/opendmtq")
        with mock.patch.dict(os.environ, {"DATABASE_URL": "postgres://odq@192.168.1.21/opendmtq"}):
            self.assertEqual(app.database_line({}), "postgres://odq@192.168.1.21/opendmtq")


class PlayersNowTest(unittest.TestCase):
    def test_who_is_playing_is_asked_through_the_servers_data_layer(self):
        # CLI-220: the server's own layer with its own settings (DATABASE_URL, else its SQLite file), the time bound from
        # the program's clock: SQLite's clock (strftime) and SQLite's own class read the file alone.
        self.assertIn('require "/opt/opendmtq/game/src/data/db.php"', app.PLAYERS_NOW)
        self.assertIn("OdqDb::open(OdqDbSettings::current()->forTool()", app.PLAYERS_NOW)
        self.assertIn('[":since" => time() - 900]', app.PLAYERS_NOW)
        for old in ("SQLite3", "strftime", "/data/dmtq.db3"):
            self.assertNotIn(old, app.PLAYERS_NOW)


class ComposeTest(unittest.TestCase):
    """The Docker command line: each step in the tools container, the rest on this PC."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.data = os.path.join(self.root, "data")
        os.makedirs(os.path.join(self.data, "state"))
        self.env_file = os.path.join(self.root, ".env")
        self.calls = []
        self.real_compose = app.system.compose
        patches = [mock.patch.multiple(app, ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data),
                   mock.patch.multiple("opendmtq_cli.system", ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data,
                                       compose=self.compose, make_data_dirs=lambda: None, build=lambda *a, **k: None),
                   mock.patch.dict(os.environ, {k: "" for k in db.PART_KEYS})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def compose(self, *args, extra_env=None, check=True, capture=False, send=None):
        """docker compose, standing in: a step of db.py runs here with the container's standard input and its /data."""
        self.calls.append((args, dict(extra_env or {}), send))
        if "python3" in args and "-c" in args:
            # The step's inputs, the container's /data named as this test's data folder once.
            step = json.loads(send)
            step["args"] = [self.here(a) for a in step["args"]]
            out = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(json.dumps(step))), mock.patch("sys.stdout", out):
                db.main()
            return subprocess.CompletedProcess(args, 0, "compose's own line\n" + out.getvalue(), "")
        return subprocess.CompletedProcess(args, 0, "", "")

    def here(self, value):
        """A step's argument with the container's /data as this test's data folder."""
        if isinstance(value, dict):
            return {k: self.here(v) for k, v in value.items()}
        if isinstance(value, str):
            return value.replace("/data/", self.data + "/")
        return value

    def test_each_step_runs_in_the_tools_container_with_its_inputs_on_standard_input(self):
        # CLI-213: the command line's own modules and the schema mounted read-only, the step's inputs (a password among
        # them) on its standard input alone, isolated Python; the answer read from its last line.
        env.save(self.env_file, {"DATABASE_URL": "postgres://x@h/n", "DATABASE_PASSWORD": "pw-in-env"})
        place = app.ComposePlace()
        answer = db.Container(app.system.db_step).run("registry")
        self.assertTrue(answer["ok"])
        args, extra, _ = self.calls[-1]
        self.assertIn("-T", args[:args.index("--entrypoint")])
        self.assertIn(f"{self.root}/cli:/opt/opendmtq-cli:ro", args)
        self.assertIn(f"{self.root}/server/schema:/opt/opendmtq-schema:ro", args)
        self.assertEqual(args[args.index("--entrypoint") + 1:args.index("--entrypoint") + 5], ("python3", "tools", "-I", "-c"))
        self.assertEqual(extra["OPENDMTQ_SCHEMA"], "/opt/opendmtq-schema/schema.json")
        self.assertEqual(place.environ()["DATABASE_PASSWORD"], "pw-in-env")
        db.Container(app.system.db_step).run("look", place.environ())
        args, extra, sent = self.calls[-1]
        self.assertIn("pw-in-env", sent)
        self.assertFalse(any("pw-in-env" in str(a) for a in [*args, *extra.values()]))

    def test_a_step_longer_than_a_variable_can_be(self):
        # CLI-213: a certificate authority's file of 256 KB, the most one may be, reaches the step whole: Linux takes 128 KB in
        # one variable or argument of a program.
        given = "-----BEGIN CERTIFICATE-----\n" + "A" * (256 * 1024)
        with mock.patch.dict(db.STEPS, {"registry": lambda text: {"ok": True, "length": len(text), "same": text == given}}):
            self.assertEqual(db.Container(app.system.db_step).run("registry", given), {"ok": True, "length": len(given), "same": True})
        self.assertLess(max(len(str(a)) for a in [*self.calls[-1][0], *self.calls[-1][1].values()]), 4096)

    def test_what_is_sent_reaches_the_command(self):
        # CLI-213: the real way to Docker Compose: its standard input is the step, whole.
        came = []
        with mock.patch.object(app.system, "compose", self.real_compose), mock.patch.object(app.system, "require_docker"), \
                mock.patch.object(app.system, "require_compose"), mock.patch.object(app.system, "ensure_own_project"), \
                mock.patch.object(app.system, "tidy_env"), mock.patch.object(app.system, "compose_env", lambda extra: dict(os.environ)), \
                mock.patch("subprocess.run", lambda cmd, **how: came.append((cmd, how)) or subprocess.CompletedProcess(cmd, 0, "", "")):
            app.system.compose("run", "tools", send="x" * 300000, capture=True)
        self.assertEqual((came[0][0], len(came[0][1]["input"])), (["docker", "compose", "run", "tools"], 300000))

    def test_password_files_are_read_here_and_data_named_as_the_container_sees_it(self):
        # CLI-214: the tools container sees no file of this PC's outside data/: a password's file is read here and the
        # step gets its first line; a certificate under data/ is named under /data; the SQLite file is /data/state's.
        secret = os.path.join(self.root, "pw")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("from-the-file\n")
        env.save(self.env_file, {"DATABASE_URL": f"postgres://x@h/n?tls=verify&ca={self.data}/secrets/ca.pem",
                                 "DATABASE_PASSWORD_FILE": secret})
        environ = app.ComposePlace().environ()
        self.assertEqual(environ["DATABASE_PASSWORD"], "from-the-file")
        self.assertNotIn("DATABASE_PASSWORD_FILE", environ)
        self.assertEqual(environ["DATABASE_URL"], "postgres://x@h/n?tls=verify&ca=/data/secrets/ca.pem")
        self.assertEqual(environ["OPENDMTQ_DB"], "/data/state/dmtq.db3")
        self.assertEqual(app.ComposePlace().on_this_pc("/data/state/dmtq.db3"), os.path.join(self.data, "state", "dmtq.db3"))

    def test_a_compose_file_that_hands_no_database_url_on_refuses_the_move(self):
        # CLI-214: .env would name one database and the containers use another: refused, nothing changed.
        with open(os.path.join(self.root, "compose.yaml"), "w", encoding="utf-8") as f:
            f.write("services:\n  server:\n    environment:\n      PUBLIC_HOST: x\n  admin:\n    environment:\n      X: y\n")
        out = io.StringIO()
        with mock.patch("sys.stderr", out), mock.patch("sys.stdout", io.StringIO()):
            with self.assertRaises(SystemExit):
                app.run_db("db-move", argparse.Namespace(url="postgres://x@h/n", password_file=None, replace=False))
        self.assertIn("this copy's compose.yaml hands no DATABASE_URL to its server service: update OpenDMTQ first; "
                      "nothing changed", out.getvalue())
        self.assertFalse(os.path.exists(self.env_file))
        # Once it does (both services), the step goes on to the test.
        with open(os.path.join(self.root, "compose.yaml"), "w", encoding="utf-8") as f:
            f.write("services:\n  server:\n    environment:\n      DATABASE_URL: ${DATABASE_URL:-}\n  admin:\n"
                    "    environment:\n      DATABASE_URL: ${DATABASE_URL:-}\n")
        self.assertIsNone(app.ComposePlace().unheard("DATABASE_URL"))

    def test_up_says_a_network_database_that_does_not_answer(self):
        # DEP-306: before anything starts on it, in the Database group's words; on SQLite nothing is asked.
        self.assertIsNone(app.database_problem())
        self.assertEqual(self.calls, [])
        env.save(self.env_file, {"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"})
        with mock.patch.object(db.Container, "run", lambda self, step, *args: dict(NOTHING_THERE, ok=True, state="down")):
            self.assertEqual(app.database_problem(), "mariadb://opendmtq@192.168.1.20:3306/opendmtq: nothing answers at "
                                                     "192.168.1.20:3306")

    def test_a_database_of_this_pcs_own_answers_before_a_step_reads_it(self):
        # CLI-260: after ./opendmtq down there is no mariadb (or postgres) container, and a step runs in a container of its
        # own that starts none (--no-deps): up stopped with "the name mariadb is not found", restart with "database backup
        # failed". The service .env asks for is started first and waited for until healthy; the command's end stops it
        # again where the server does not run, and leaves it where the server runs on it.
        self.bundled_compose()
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791", "COMPOSE_PROFILES": "mariadb",
                                 "DATABASE_URL": app.BUNDLED["mariadb"]})
        states = {"server": None, "mariadb": None}

        def compose(*args, extra_env=None, check=True, capture=False, send=None):
            self.calls.append((args, dict(extra_env or {}), send))
            if "--wait" in args:
                states["mariadb"] = "running"
            elif "stop" in args:
                states["mariadb"] = "exited"
            if "python3" in args:
                # The step reaches the database only where its service runs, as Docker's names do.
                answer = ({"ok": True, "dialect": "mariadb", "state": "ok"} if states["mariadb"] == "running" else
                          {"ok": False, "dialect": "mariadb", "state": "down", "why": "name",
                           "detail": "the name mariadb is not found"})
                return subprocess.CompletedProcess(args, 0, json.dumps(answer) + "\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.multiple("opendmtq_cli.system", compose=compose,
                                 health_of=lambda s: "healthy" if states.get(s) == "running" else states.get(s),
                                 container_state=lambda s="server": states.get(s)):
            self.assertIsNone(app.database_problem())
            said = [c[0] for c in self.calls]
            self.assertEqual(said[0], ("--profile", "mariadb", "up", "-d", "--wait", "mariadb"))
            self.assertIn("python3", said[1])
            # The command ends with the server stopped (a look, a backup after down): the service goes again.
            app.system.backing_left()
            self.assertEqual(self.calls[-1][0], ("--profile", "mariadb", "stop", "mariadb"))
            # Running and healthy: nothing started, nothing stopped.
            del self.calls[:]
            states["mariadb"] = "running"
            self.assertIsNone(app.database_problem())
            app.system.backing_left()
            self.assertEqual([c[0] for c in self.calls if "python3" not in c[0]], [])
            # up: started for its check, kept, as the server runs on it at the command's end.
            states["mariadb"] = None
            self.assertIsNone(app.database_problem())
            states["server"] = "running"
            app.system.backing_left()
            self.assertNotIn("stop", self.calls[-1][0])
            # No profile of this PC's own in .env (a database server elsewhere): nothing to start.
            env.save(self.env_file, {"COMPOSE_PROFILES": "", "DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"})
            del self.calls[:]
            app.database_problem()
            self.assertFalse(any("--wait" in c[0] for c in self.calls))

    def bundled_compose(self):
        """A compose.yaml with the bundled database and cache services under their profiles, and DATABASE_URL and
        CACHE_URL handed to the server's containers."""
        with open(os.path.join(self.root, "compose.yaml"), "w", encoding="utf-8") as f:
            f.write("services:\n  server:\n    environment:\n      DATABASE_URL: ${DATABASE_URL:-}\n"
                    "      CACHE_URL: ${CACHE_URL:-}\n  admin:\n    environment:\n      DATABASE_URL: ${DATABASE_URL:-}\n"
                    "      CACHE_URL: ${CACHE_URL:-}\n  mariadb:\n    profiles: [mariadb]\n  postgres:\n    profiles: [postgres]\n"
                    "  valkey:\n    profiles: [valkey]\n")

    def test_db_use_again_on_the_database_the_server_runs_on_does_not_wait(self):
        # CLI-269: `db use mariadb` with the server on the bundled MariaDB already: the service answers, with this
        # server's worker's lease there, which ends the wait at once; the move after says the data is there already.
        # Before: two minutes of tests, then "the mariadb service did not answer within two minutes: in_use".
        self.bundled_compose()
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791", "COMPOSE_PROFILES": "mariadb",
                                 "DATABASE_URL": "mariadb://opendmtq@mariadb:3306/opendmtq"})
        tests = []
        moves = []
        answer = {"ok": False, "why": "in_use", "detail": ""}
        with mock.patch.object(app, "run_db", lambda name, args: moves.append((name, args.url)) or 0), \
                mock.patch.object(db.Container, "run", lambda c, step, *a: tests.append(step) or answer), \
                mock.patch.object(app, "time") as clock:
            clock.sleep = lambda s: None
            self.assertEqual(app.cmd_db_use(argparse.Namespace(what="mariadb", replace=False)), 0)
        self.assertEqual(tests, ["test"])
        self.assertEqual(moves, [("db-move", "mariadb://opendmtq@mariadb:3306/opendmtq")])

    def test_db_use_starts_the_bundled_database_and_moves_the_data_there(self):
        # CLI-222: a random password made once into data/secrets (its owner only), the profile in COMPOSE_PROFILES, the
        # service started and waited for, then the move to it with that password's file; back to SQLite, the bundled
        # one stopped and its profile out, its data kept.
        self.bundled_compose()
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        moves = []
        tests = []

        def fake_run_db(name, args):
            moves.append((name, args.url, args.password_file))
            if name == "db-move":
                env.save(self.env_file, {"DATABASE_URL": args.url} if args.url != "sqlite:" else {})
                if args.url == "sqlite:":
                    env.drop(self.env_file, ("DATABASE_URL",))
            return 0

        with mock.patch.object(app, "run_db", fake_run_db), \
                mock.patch.object(db.Container, "run", lambda c, step, *a: tests.append((step, a)) or {"ok": True}), \
                mock.patch.object(app, "time") as clock:
            clock.sleep = lambda s: None
            self.assertEqual(app.cmd_db_use(argparse.Namespace(what="mariadb", replace=False)), 0)
            secret = os.path.join(self.data, "secrets", "db-password")
            self.assertEqual(stat.S_IMODE(os.stat(secret).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(secret)).st_mode), 0o700)
            password = read(secret).strip()
            self.assertGreaterEqual(len(password), 24)
            self.assertEqual(env.load(self.env_file)["COMPOSE_PROFILES"], "mariadb")
            self.assertIn((("--profile", "mariadb", "up", "-d", "mariadb"), {}), [(c[0], {}) for c in self.calls])
            # Waited for as the server reaches it, with its password.
            self.assertEqual(tests[0], ("test", ({"DATABASE_URL": "mariadb://opendmtq@mariadb:3306/opendmtq",
                                                  "DATABASE_PASSWORD": password},)))
            self.assertEqual(moves[-1], ("db-move", "mariadb://opendmtq@mariadb:3306/opendmtq", secret))
            # The same password the next time: the service keeps the one it was made with.
            self.assertEqual(app.cmd_db_use(argparse.Namespace(what="mariadb", replace=True)), 0)
            self.assertEqual(read(secret).strip(), password)
            self.assertEqual(app.cmd_db_use(argparse.Namespace(what="sqlite", replace=False)), 0)
            self.assertEqual(moves[-1], ("db-move", "sqlite:", None))
            self.assertNotIn("COMPOSE_PROFILES", env.load(self.env_file))
            self.assertIn(("--profile", "mariadb", "stop", "mariadb"), [c[0] for c in self.calls])

    def test_db_use_needs_the_services_compose_file(self):
        # CLI-222: a compose.yaml without the bundled service: said, nothing started or written.
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        before = read(self.env_file)
        out = io.StringIO()
        with mock.patch("sys.stderr", out), self.assertRaises(SystemExit):
            app.cmd_db_use(argparse.Namespace(what="postgres", replace=False))
        self.assertIn("this copy's compose.yaml has no postgres service: update OpenDMTQ first; nothing changed",
                      out.getvalue())
        self.assertEqual(read(self.env_file), before)
        self.assertEqual(self.calls, [])

    def test_cache_use_valkey_starts_the_bundled_cache(self):
        # CLI-222: the bundled Valkey: its password made, its profile on, waited for, then the cache used with it;
        # cache off stops it and takes its profile out.
        self.bundled_compose()
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        used = []

        def dispatch(commands, name, args):
            used.append((name, args.url if hasattr(args, "url") else None))
            if name == "cache-use":
                env.save(self.env_file, {"CACHE_URL": args.url})
            if name == "cache-off":
                env.drop(self.env_file, ("CACHE_URL",))
            return 0

        with mock.patch.object(db, "dispatch", dispatch), \
                mock.patch.object(db.Container, "run", lambda c, step, *a: {"ok": True}):
            self.assertEqual(app.run_db("cache-use", argparse.Namespace(url="valkey", password_file=None)), 0)
            self.assertEqual(used[-1], ("cache-use", "redis://opendmtq@valkey:6379/0"))
            self.assertTrue(os.path.isfile(os.path.join(self.data, "secrets", "cache-password")))
            self.assertEqual(env.load(self.env_file)["COMPOSE_PROFILES"], "valkey")
            self.assertEqual(app.run_db("cache-off", argparse.Namespace()), 0)
            self.assertNotIn("COMPOSE_PROFILES", env.load(self.env_file))
            self.assertIn(("--profile", "valkey", "stop", "valkey"), [c[0] for c in self.calls])

    def test_the_dump_is_written_where_the_container_can_and_moved_here(self):
        # CLI-213: the step writes the dump under /data/backups (the container's own name for data/backups), and the
        # file comes to the path asked for on this PC; nothing of the step's own is left beside the backups.
        prepared(os.path.join(self.data, "state", "dmtq.db3"), players=2)
        target = os.path.join(self.root, "support", "dump.jsonl")
        os.makedirs(os.path.dirname(target))
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(db.Commands(app.ComposePlace(), db.Container(app.system.db_step)).dump(target), 0)
        step = json.loads(self.calls[-1][2])
        self.assertEqual(step["step"], "dump")
        self.assertTrue(step["args"][1].startswith("/data/backups/.dump-"), step["args"][1])
        self.assertTrue(read(target).startswith('{"opendmtq-dump": 2'))
        self.assertEqual(os.listdir(os.path.join(self.data, "backups")), [])

    def test_the_migrations_run_in_the_servers_image(self):
        # CLI-213: setup-db.php in the server's own image, its /data the state folder (the tools container's
        # /data/state).
        place = app.ComposePlace()
        place.migrate({"OPENDMTQ_DB": "/data/state/dmtq.db3", "OPENDMTQ_STATE": "/data/state", "OPENDMTQ_ROOT": "/x"},
                      ["--migrate-only"])
        args, extra, _ = self.calls[-1]
        self.assertEqual(args[:3], ("run", "--rm", "--no-deps"))
        self.assertEqual(args[args.index("--entrypoint"):], ("--entrypoint", "php", "server",
                                                             "/opt/opendmtq/game/bin/setup-db.php", "--migrate-only"))
        self.assertEqual(extra, {"OPENDMTQ_DB": "/data/dmtq.db3", "OPENDMTQ_STATE": "/data"})

    @staticmethod
    def container_env(service, args, extra):
        """The environment `docker compose run` gives a container: the service's own from compose.yaml (here what .env
        hands the server's service), then each -e: NAME=VALUE as written, NAME from compose's own environment (extra)."""
        out = dict(service)
        for i, a in enumerate(args):
            if a == "-e":
                name, eq, value = args[i + 1].partition("=")
                out[name] = value if eq else extra.get(name, "")
        return out

    def test_a_move_back_to_sqlite_prepares_the_file_not_the_database_env_names(self):
        # CLI-232: the server's service hands its container the database .env names (compose.yaml: DATABASE_URL and the
        # rest from .env): the migrations' runner for a move gets each database setting the move leaves out written out
        # empty, so a move back to SQLite prepares the file (before, it prepared the database .env still named, and the copy
        # stopped at "there is no database named ."); a move to another server gets its own and nothing of the old one's.
        service = {"DATABASE_URL": "postgres://opendmtq@postgres:5432/opendmtq",
                   "DATABASE_PASSWORD_FILE": "/run/secrets/database-password", "DATABASE_PERSISTENT": "yes"}
        place = app.ComposePlace()
        target, _, _ = db.Commands(place, db.Container(app.system.db_step)).target("sqlite:")
        place.migrate(target, ["--migrate-only"])
        args, extra, _ = self.calls[-1]
        seen = self.container_env(service, args, extra)
        self.assertEqual({k: seen.get(k) for k in db.DATABASE_KEYS}, {k: "" for k in db.DATABASE_KEYS})
        self.assertEqual(seen["OPENDMTQ_DB"], "/data/dmtq.db3")
        # Written out, no password among them; the one a network database's move has goes by its name alone.
        place.migrate({"DATABASE_URL": "mariadb://opendmtq@mariadb:3306/opendmtq", "DATABASE_PASSWORD": "pw-of-the-new"},
                      ["--migrate-only"])
        args, extra, _ = self.calls[-1]
        seen = self.container_env(service, args, extra)
        self.assertEqual(seen["DATABASE_URL"], "mariadb://opendmtq@mariadb:3306/opendmtq")
        self.assertEqual(seen["DATABASE_PASSWORD"], "pw-of-the-new")
        self.assertEqual((seen["DATABASE_PASSWORD_FILE"], seen["DATABASE_PERSISTENT"]), ("", ""))
        self.assertFalse(any("pw-of-the-new" in a for a in args))
        self.assertIn("DATABASE_PASSWORD_FILE=", args)

    def test_files_the_containers_would_not_find_are_refused(self):
        # CLI-233: on Docker Compose the server's containers see data/secrets at its path on this PC and no other folder:
        # a certificate or key an address names elsewhere, or by a path relative to somewhere, is refused in words before
        # anything is asked (before, it went on to a test in the tools container, which said the file could not be read); one
        # in data/secrets by its path here goes on.
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        with open(os.path.join(self.root, "compose.yaml"), "w", encoding="utf-8") as f:
            f.write("services:\n  server:\n    environment:\n      DATABASE_URL: x\n      CACHE_URL: x\n  admin:\n"
                    "    environment:\n      DATABASE_URL: x\n      CACHE_URL: x\n")
        for name, url in (("db-move", "postgres://x@h/n?tls=verify&ca=/etc/ssl/home-ca.pem"),
                          ("db-set", f"postgres://x@h/n?tls=verify&ca={self.data}/secrets/ca.pem&cert=certs/me.pem&key=k"),
                          ("cache-use", "rediss://x@h:6379/0?ca=/srv/ca.pem")):
            with self.subTest(name=name):
                out = io.StringIO()
                before = len(self.calls)
                with mock.patch("sys.stderr", out), mock.patch("sys.stdout", io.StringIO()):
                    with self.assertRaises(SystemExit):
                        app.run_db(name, argparse.Namespace(url=url, password_file=None, replace=False))
                key = "CACHE_URL" if name.startswith("cache") else "DATABASE_URL"
                self.assertIn(f"On Docker Compose the server's containers read the files {key} names from data/secrets: ",
                              out.getvalue())
                self.assertIn(f"(put it in {self.data}/secrets and name it by its path there)", out.getvalue())
                self.assertEqual(self.calls[before:], [])
        self.assertIsNone(app.ComposePlace().files_problem(
            "DATABASE_URL", f"postgres://x@h/n?tls=verify&ca={self.data}/secrets/ca.pem&cert={self.data}/secrets/me.pem"
                            f"&key={self.data}/secrets/me.key"))

    def test_a_relative_password_file_is_read_from_the_copys_folder_as_compose_reads_it(self):
        # CLI-233: compose hands .env's password's file to the containers as a secret, a relative path from this copy's
        # folder: the steps get the same file's first line wherever the command line runs from (before, the one under the
        # folder the command was typed in).
        os.makedirs(os.path.join(self.data, "secrets"))
        with open(os.path.join(self.data, "secrets", "db-password"), "w", encoding="utf-8") as f:
            f.write("from-the-copys-folder\n")
        env.save(self.env_file, {"DATABASE_URL": "postgres://x@h/n", "DATABASE_PASSWORD_FILE": "data/secrets/db-password"})
        elsewhere = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, elsewhere)
        here = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, here)
        self.assertEqual(app.ComposePlace().environ()["DATABASE_PASSWORD"], "from-the-copys-folder")

    def test_a_password_file_the_containers_cannot_read_is_refused_when_run_as_root(self):
        # CLI-233: run as root, the containers run as www-data and get a password's file as a secret as it is: one only
        # root reads is refused, with the command that gives it to them; one they can read goes on.
        secret = os.path.join(self.root, "pw")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("made-up\n")
        os.chmod(secret, 0o600)
        place = app.ComposePlace()
        with mock.patch("os.getuid", return_value=0):
            problem = place.files_problem("DATABASE_URL", "postgres://x@h/n", secret)
            self.assertEqual(problem, f"the server's containers run as uid 33 and cannot read {secret}: sudo chown 33:33 "
                                      f"{secret} gives it to them")
            os.chmod(secret, 0o644)
            self.assertIsNone(place.files_problem("DATABASE_URL", "postgres://x@h/n", secret))
        # Not run as root: the containers run as the user who reads it here.
        os.chmod(secret, 0o600)
        with mock.patch("os.getuid", return_value=1000):
            self.assertIsNone(place.files_problem("DATABASE_URL", "postgres://x@h/n", secret))


class DataFoldersTest(unittest.TestCase):
    """The folders compose.yaml mounts from data/, made before any container starts, and data/secrets in the server's
    containers (DEP-311)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.data = os.path.join(self.root, "data")
        self.env_file = os.path.join(self.root, ".env")
        # Who each file was handed to (os.chown and os.fchown, which only root may call for another user).
        self.handed = []
        patches = [mock.patch.multiple(app, ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data),
                   mock.patch.multiple("opendmtq_cli.system", ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data),
                   mock.patch("os.chown", lambda path, uid, gid, **kw: self.handed.append((path, uid, gid))),
                   mock.patch("os.fchown", lambda fd, uid, gid: self.handed.append((os.readlink(f"/proc/self/fd/{fd}")
                                                                                     if os.path.exists("/proc/self/fd")
                                                                                     else fd, uid, gid)))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def test_every_folder_a_container_mounts_is_made_first(self):
        # DEP-311: data/secrets (its owner's alone), data/mariadb and data/postgres too (the import's container covers
        # them and the bundled services mount them: before, the list left them out and Docker made a missing one as root); run
        # as root, each handed to the containers' user.
        # As a user: made, nothing handed to anyone.
        with mock.patch("os.getuid", return_value=1000):
            app.system.make_data_dirs()
        for sub in ("secrets", "mariadb", "postgres", "state", os.path.join("https", "serve")):
            self.assertTrue(os.path.isdir(os.path.join(self.data, sub)), sub)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.data, "secrets")).st_mode), 0o700)
        self.assertEqual(self.handed, [])
        with mock.patch("os.getuid", return_value=0):
            app.system.make_data_dirs()
        for sub in ("secrets", "mariadb", "postgres"):
            self.assertIn((os.path.join(self.data, sub), 33, 33), self.handed)

    def test_compose_names_data_secrets_for_the_containers(self):
        # DEP-311: compose.yaml mounts OPENDMTQ_SECRETS at its own path in the server's, the admin pages' and the builder's
        # containers: the command line names data/secrets there once it is there (before, it never did: an address's
        # certificate in data/secrets was not in the containers); before, none (Docker would make it as root).
        with mock.patch.object(app.system, "run_ids", return_value=(1000, 1000)), \
                mock.patch.object(app.system, "code_version", return_value="0.12.0"), \
                mock.patch.object(app.system, "cannot_tell", return_value=None):
            self.assertNotIn("OPENDMTQ_SECRETS", app.system.compose_env())
            os.makedirs(os.path.join(self.data, "secrets"))
            self.assertEqual(app.system.compose_env()["OPENDMTQ_SECRETS"], os.path.join(self.data, "secrets"))

    def test_passwords_made_here_are_the_containers_users_when_run_as_root(self):
        # DEP-311: run as root, the bundled service's password and a typed one go into a data/secrets of the containers'
        # user's (www-data), and their files follow the folder's owner (before, it left both root's, 0700 and 0600, which the
        # bundled service, running as www-data, cannot read).
        with mock.patch("os.getuid", return_value=0):
            path = app.bundled_password("mariadb")
            self.assertIn((os.path.join(self.data, "secrets"), 33, 33), self.handed)
            owner = os.stat(os.path.join(self.data, "secrets")).st_uid
            self.assertIn((path + ".tmp", owner, os.stat(os.path.join(self.data, "secrets")).st_gid), self.handed)
            self.handed.clear()
            typed = db.Commands(app.ComposePlace(), db.Container(app.system.db_step)).keep_typed("typed-here")
            # As .env names it, from the install's folder (DB-174), which Docker Compose reads a secret's file from.
            self.assertEqual(typed, f"data/secrets/{db.TYPED_PASSWORD}")
            self.assertIn((os.path.join(self.data, "secrets"), 33, 33), self.handed)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)

    def test_a_bundled_databases_folder_of_another_user_is_said_before_it_starts(self):
        # DEP-311: data/mariadb that Docker made as root before this command line made it: said with the command that
        # takes it back, before .env changes or the service starts (before, it started the service, which could not write
        # there, and waited two minutes for it).
        env.save(self.env_file, {"PUBLIC_HOST": "192.168.1.10:8791"})
        with open(os.path.join(self.root, "compose.yaml"), "w", encoding="utf-8") as f:
            f.write("services:\n  mariadb:\n    image: x\n")
        calls = []
        real_access = os.access
        with mock.patch.object(app.system, "compose", lambda *a, **k: calls.append(a)), \
                mock.patch("os.access", lambda p, mode: False if p == os.path.join(self.data, "mariadb") else
                           real_access(p, mode)), \
                mock.patch.object(app.system, "run_ids", return_value=(1000, 1000)):
            out = io.StringIO()
            with mock.patch("sys.stderr", out), mock.patch("sys.stdout", io.StringIO()), self.assertRaises(SystemExit):
                app.bundled_up("mariadb")
        self.assertIn(f"data/mariadb belongs to another user, and the mariadb service runs as uid 1000: take it back once "
                      f"with sudo chown -R 1000:1000 {self.data}/mariadb", out.getvalue())
        self.assertEqual(calls, [])
        self.assertNotIn("COMPOSE_PROFILES", env.load(self.env_file))


class DamagedWordsTest(unittest.TestCase):
    """CLI-345: the commands say of a damaged database what the repair says."""

    def test_they_are_the_same(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        repair = importlib.import_module("opendmtq_tools.repair")
        for found in (("file is not a database", "opendmtq-server-backup-20261203-120000-daily.tar.gz"), ("a folder is in its place", "")):
            self.assertEqual(db.damaged_words(found, repair.cli()), repair.damaged_words(found))


if __name__ == "__main__":
    unittest.main()
