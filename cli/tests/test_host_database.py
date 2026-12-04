"""Tests for a host install's and the Windows bundle's database (host/opendmtq_host/database.py and its callers): the
settings .env hands the server's programs, the database keeper on SQLite alone, the start's migrations by the runner on
whichever database .env names, the setup's look at the accounts, status, and what the install brings for the drivers."""

import argparse
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from .sandbox import game_database, killed_server

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def read(*parts):
    """A file of the repository, whole."""
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


class HostCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The host program as its own Python finds it (its paths module puts the command line and the tools on the path).
        sys.path.insert(0, os.path.join(REPO, "host"))
        from opendmtq_host import commands, database, folders, server, setup
        cls.database, cls.folders, cls.server, cls.setup, cls.commands = database, folders, server, setup, commands

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.data = os.path.join(self.root, "data")
        os.makedirs(os.path.join(self.data, "state"))
        self.sqlite = os.path.join(self.data, "state", "dmtq.db3")
        patches = [mock.patch.multiple(self.database, SQLITE_FILE=self.sqlite, DATA=self.data, ROOT=self.root),
                   # The process's own settings never count here, but where a test sets them.
                   mock.patch.dict(os.environ, {k: "" for k in self.database.db.PART_KEYS})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def accounts_file(self, path, n):
        """A SQLite file with n site accounts (the table as the server makes it)."""
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE SiteUser (name TEXT PRIMARY KEY COLLATE NOCASE, pass TEXT NOT NULL)")
        con.executemany("INSERT INTO SiteUser (name, pass) VALUES (?, 'x')", [(f"player{i}",) for i in range(n)])
        con.commit()
        con.close()


class ProgramsEnvironmentTest(HostCase):
    def test_env_hands_the_database_the_cache_and_the_behaviour_settings_on(self):
        # DEP-300: Apache with PHP and the admin pages get DATABASE_URL, its password's file, CACHE_URL and METRICS from
        # .env as every other setting; the process's own environment counts over .env; an empty line is no setting.
        values = {"PUBLIC_HOST": "192.168.1.10:8791", "DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq",
                  "DATABASE_PASSWORD_FILE": "/srv/secrets/db", "CACHE_URL": "redis://192.168.1.20:6379/0",
                  "METRICS": "off", "LOG_FORMAT": ""}
        found = {"php": "php", "java": "java"}
        for make in (self.folders.server_env, self.folders.tools_env):
            e = make(values, found)
            self.assertEqual(e["DATABASE_URL"], "mariadb://opendmtq@192.168.1.20/opendmtq", make.__name__)
            self.assertEqual(e["DATABASE_PASSWORD_FILE"], "/srv/secrets/db")
            self.assertEqual(e["CACHE_URL"], "redis://192.168.1.20:6379/0")
            self.assertEqual(e["METRICS"], "off")
            self.assertEqual(e.get("LOG_FORMAT", ""), "")
            # The SQLite file still named, for whatever reads it without DATABASE_URL (the layer reads DATABASE_URL first).
            self.assertTrue(e["OPENDMTQ_DB"].replace("\\", "/").endswith("data/state/dmtq.db3"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": "postgres://opendmtq@other/opendmtq"}):
            self.assertEqual(self.folders.server_env(values, found)["DATABASE_URL"], "postgres://opendmtq@other/opendmtq")
            self.assertEqual(self.database.database_environ(values)["DATABASE_URL"], "postgres://opendmtq@other/opendmtq")

    def test_the_admin_pages_run_the_installs_own_php(self):
        # WIN-490: the admin pages prepare a database before a move and check a backup before a restore with the
        # migrations' runner (admin/core.py setup_db_command: OPENDMTQ_PHP, else php on the PATH): the PHP the server runs
        # with, by its path, and the runner beside it. The Windows zip's PHP is on no PATH: before, every move from the
        # pages stopped at "PHP's command line ... is not on this PC" and every restore failed; its php.ini (PDO's
        # drivers) through PHPRC, as the server's programs have it.
        bundle_php = "C:/B/runtime/php/php.exe"
        with mock.patch.multiple(self.folders, WINDOWS=True, BUNDLE="C:/B", RUN="C:/B/.host/run"):
            e = self.folders.tools_env({"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": bundle_php})
        self.assertEqual(e["OPENDMTQ_PHP"], bundle_php)
        self.assertEqual(e["PHPRC"], "C:/B/.host/run")
        self.assertTrue(e["OPENDMTQ_SETUP_DB"].replace("\\", "/").endswith("/server/game/bin/setup-db.php"))
        self.assertTrue(os.path.isfile(e["OPENDMTQ_SETUP_DB"]))
        # A Mac's Homebrew PHP, which a service's PATH may lack, and Linux's: named the same way; no PHPRC there (the
        # system's own php.ini applies).
        e = self.folders.tools_env({"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": "/opt/homebrew/opt/php/bin/php"})
        self.assertEqual(e["OPENDMTQ_PHP"], "/opt/homebrew/opt/php/bin/php")
        self.assertEqual(e.get("PHPRC"), os.environ.get("PHPRC"))

    def test_the_data_layer_reads_the_installs_own_file_by_default(self):
        # DEP-300: nothing set: the SQLite file in data/state, as before 0.12.0.
        s = self.database.database_settings({})
        self.assertEqual((s.dialect, s.path), ("sqlite", self.sqlite))
        self.assertEqual(self.database.described({}), "SQLite, a file on this PC")
        self.assertEqual(self.database.described({"DATABASE_URL": "postgres://odq:pw@192.168.1.20/opendmtq"}),
                         "postgres://odq@192.168.1.20:5432/opendmtq")


class KeeperTest(HostCase):
    def make_server(self, values):
        """The server's program, its programs' commands only (nothing started, no log opened)."""
        s = self.server.Server.__new__(self.server.Server)
        s.values, s.found = dict(values, PUBLIC_HOST="192.168.1.10:8791"), {"php": "php", "httpd": "httpd"}
        return s

    def test_the_keeper_keeps_sqlite_alone(self):
        # DEP-301: the default file and a sqlite: DATABASE_URL's file have their keeper; a network database none (it has
        # no file to keep open).
        self.assertEqual(self.make_server({}).commands()["keeper"][0][-1], self.sqlite)
        other = os.path.join(self.root, "other.db3")
        self.assertEqual(self.make_server({"DATABASE_URL": f"sqlite://{other}"}).commands()["keeper"][0][-1], other)
        programs = self.make_server({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"}).commands()
        self.assertNotIn("keeper", programs)
        self.assertEqual(sorted(programs), ["admin", "apache"])

    def test_the_admin_pages_hear_how_a_visit_came(self):
        # ADM-178: waitress 3 (the Windows bundle's, macOS's, Debian 13's) drops X-Forwarded-For, -Host and -Proto unless told
        # not to: the pages then took their own loopback address for the browser's, and a tunnel's visits for this PC's own.
        admin = self.make_server({}).commands()["admin"][0]
        self.assertLess(admin.index("waitress"), admin.index("--no-clear-untrusted-proxy-headers"))
        self.assertEqual(admin[-1], "opendmtq_tools.admin:app")


class StopTest(HostCase):
    def played(self, path):
        con = sqlite3.connect(path)
        try:
            return con.execute("SELECT COUNT(*) FROM Play").fetchone()[0]
        finally:
            con.close()

    def test_a_stop_leaves_the_database_in_one_file(self):
        # DEP-400: the server's programs are ended with the database open, so what was played last stays in dmtq.db3-wal. The
        # server's own stop (Ctrl+C, the Server page, the service) moves it into the file once they have ended.
        killed_server(self.sqlite)
        self.assertIn("dmtq.db3-wal", os.listdir(os.path.dirname(self.sqlite)))
        s = self.server.Server.__new__(self.server.Server)
        s.values, s.procs, s.builder, s.stopped_by_page, s.stopping, s.log = {}, {}, None, False, mock.Mock(), mock.Mock()
        s.stop()
        self.assertEqual(os.listdir(os.path.dirname(self.sqlite)), ["dmtq.db3"])
        self.assertEqual(self.played(self.sqlite), 5)

    def test_the_command_does_it_for_a_server_that_was_ended(self):
        # DEP-400: on Windows the command ends the server, and a window that is closed ends it too: the command then moves the log.
        for pids in ([None], [4321, 4321, None]):
            killed_server(self.sqlite)
            with mock.patch.object(self.commands, "running_pid", side_effect=pids), mock.patch.object(os, "kill") as kill, \
                    mock.patch.object(self.commands.time, "sleep"), mock.patch.object(self.commands, "ok") as ok:
                self.assertEqual(self.commands.cmd_stop(None), 0)
            self.assertEqual((kill.call_count, ok.call_args.args), ((1, ("stopped",)) if pids[0] else (0, ("not running",))))
            self.assertEqual(os.listdir(os.path.dirname(self.sqlite)), ["dmtq.db3"])
            self.assertEqual(self.played(self.sqlite), 5)
            os.remove(self.sqlite)

    def test_nothing_is_lost_where_it_cannot_be_done(self):
        # Another program reads the file: the log stays for the next start, and why is said. A server never started: no file is made;
        # a database server has none.
        self.assertEqual(self.database.database_in_one_file({}), "")
        self.assertEqual(os.listdir(os.path.dirname(self.sqlite)), [])
        self.assertEqual(self.database.database_in_one_file({"DATABASE_URL": "postgres://opendmtq@192.168.1.20/opendmtq"}), "")
        killed_server(self.sqlite)
        reader = sqlite3.connect(self.sqlite, isolation_level=None)
        reader.execute("BEGIN")
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM Play").fetchone()[0], 5)
        with mock.patch.object(self.database.one_file, "WAIT", 0.1):
            self.assertEqual(self.database.database_in_one_file({}), "another program has it open")
        reader.close()
        self.assertEqual(self.played(self.sqlite), 5)


class StartTest(HostCase):
    def prepare(self, values, problem=None, runner=(0, b"")):
        """Server.prepare() with everything it starts stood in for: (the runner's command, what die() said or None).
        runner: the migrations' runner's status and what it writes on its errors' stream."""
        import io
        s = self.server.Server.__new__(self.server.Server)
        s.values, s.found = dict(values, PUBLIC_HOST="192.168.1.10:8791"), {"php": "php", "httpd": "httpd"}
        s.log = io.BytesIO()
        self.log = s.log
        ran = []

        def run(cmd, **kwargs):
            ran.append(cmd)
            if any(str(part).endswith("setup-db.php") for part in cmd):
                return subprocess.CompletedProcess(cmd, runner[0], b"migrations: none to run\n", runner[1])
            return subprocess.CompletedProcess(cmd, 0, "", "")

        said = []
        # The run folder the test's own: Apache's check keeps what it passed there (server.check_apache).
        run_folder = os.path.join(self.root, "run")
        os.makedirs(run_folder, exist_ok=True)
        patches = [mock.patch.multiple(self.server, choose_admin_port=lambda v: 18791, write_configs=lambda v, f: None,
                                       tool=lambda *a, **k: 0, DATA=self.data, APP=self.root, RUN=run_folder,
                                       database_problem=lambda v: problem,
                                       die=lambda msg, code=1: (said.append(msg), sys.exit(code))),
                   mock.patch.object(self.server.subprocess, "run", run),
                   mock.patch.object(self.server.env, "write_private", lambda path, text: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        try:
            s.prepare()
        except SystemExit:
            pass
        return ran, (said[0] if said else None)

    def test_the_runner_prepares_the_database_env_names(self):
        # DEP-302: setup-db.php without a file: the programs' environment names the database (DATABASE_URL, else the
        # SQLite file), so that a network database is prepared too.
        ran, said = self.prepare({})
        self.assertIsNone(said)
        runner = next(cmd for cmd in ran if any(str(part).endswith("setup-db.php") for part in cmd))
        self.assertTrue(runner[-1].endswith(os.path.join("server", "game", "bin", "setup-db.php")), runner)

    def test_a_network_database_that_does_not_answer_stops_the_start_in_words(self):
        # DEP-302: said before PHP would say it in its own words, with the command that says more; nothing run.
        ran, said = self.prepare({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"},
                                 problem="mariadb://opendmtq@192.168.1.20:3306/opendmtq: nothing answers at 192.168.1.20:3306")
        self.assertEqual(said, "the database cannot be used: mariadb://opendmtq@192.168.1.20:3306/opendmtq: nothing answers "
                               "at 192.168.1.20:3306. The server keeps its data there (DATABASE_URL in .env); ./opendmtq "
                               "db says more")
        self.assertFalse(any(any(str(part).endswith("setup-db.php") for part in cmd) for cmd in ran))

    def test_the_runners_own_reason_is_said_when_it_stops_the_start(self):
        # CLI-267: the migrations' runner stopping with a reason of its own on its errors' stream ("opendmtq: ...", as for
        # a database another running server uses, status 5): the start says that reason (in the Windows window too),
        # everything it said still in the programs' log (before: "could not be prepared (see programs.log)" for any).
        why = ("another OpenDMTQ server, at 192.168.1.20:8791, is using this database now: this server starts on it once "
               "that one has stopped")
        ran, said = self.prepare({}, runner=(5, f"opendmtq: {why}\n".encode()))
        self.assertEqual(said, f"the database could not be prepared: {why}")
        self.assertIn(b"migrations: none to run", self.log.getvalue())
        self.assertIn(why.encode(), self.log.getvalue())
        # CLI-344: without a reason of its own, how it ended and the last it said as it is; ended from outside, its own lines are none.
        ran, said = self.prepare({}, runner=(255, b"PHP Fatal error: x\n"))
        self.assertRegex(said, r"^the database could not be prepared \(exit status 255\)\. The end of its log \(all of it: .*programs\.log\):\n"
                               r"  migrations: none to run\n  PHP Fatal error: x$")
        ran, said = self.prepare({}, runner=(-9, b"opendmtq: something small\n"))
        self.assertRegex(said, r"^the database could not be prepared \(ended from outside by signal 9\)\. The end of its log")

    def test_the_problem_is_said_in_the_database_groups_words(self):
        # DEP-302: database_problem() from the layer's look, None on SQLite without asking anything.
        self.assertIsNone(self.database.database_problem({}))
        look = {"state": "down", "why": "login", "detail": "Access denied", "dialect": "mariadb",
                "shown": "mariadb://opendmtq@192.168.1.20:3306/opendmtq", "host": "192.168.1.20", "port": 3306}
        with mock.patch.object(self.database.db, "step_look", return_value=look):
            self.assertEqual(self.database.database_problem({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"}),
                             "mariadb://opendmtq@192.168.1.20:3306/opendmtq: the user or the password is not right")
        with mock.patch.object(self.database.db, "step_look", return_value=dict(look, state="preparing")):
            self.assertIsNone(self.database.database_problem({"DATABASE_URL": "mariadb://opendmtq@192.168.1.20/opendmtq"}))


def own_backup(folder, name="opendmtq-server-backup-20261126-191900-stop.tar.gz"):
    """A backup that can be put back, in folder: its name."""
    os.makedirs(folder, exist_ok=True)
    with tarfile.open(os.path.join(folder, name), "w:gz") as tar:
        one = tarfile.TarInfo("dmtq.db3")
        one.size = len(game_database())
        tar.addfile(one, io.BytesIO(game_database()))
    return name


class SetupTest(HostCase):
    def test_the_setup_counts_the_accounts_in_the_database_env_names(self):
        # DEP-303: the accounts of the server's database, whichever it is: the install's own file, another a sqlite: URL
        # names; none in a file without the table or with no file at all.
        self.assertEqual(self.database.accounts({}), 0)
        self.accounts_file(self.sqlite, 2)
        self.assertEqual(self.database.accounts({}), 2)
        other = os.path.join(self.root, "other.db3")
        self.accounts_file(other, 5)
        self.assertEqual(self.database.accounts({"DATABASE_URL": f"sqlite://{other}"}), 5)
        sqlite3.connect(os.path.join(self.root, "empty.db3")).close()
        self.assertEqual(self.database.accounts({"DATABASE_URL": f"sqlite://{self.root}/empty.db3"}), 0)
        with mock.patch.multiple(self.setup, have_game_data=lambda: True, have_base_apk=lambda: True,
                                 app_manifest=lambda: {"host": "192.168.1.10:8791"}):
            self.assertTrue(self.setup.setup_finished({"PUBLIC_HOST": "192.168.1.10:8791"}))

    def test_setup_database_takes_the_moves_two_choices(self):
        # DB-163: ./opendmtq setup --database URL --use-data (or --replace) hands db move the choice for another server's
        # data there; neither is none; both together are refused by the command line itself (before: setup had neither,
        # and its move always went as if neither was given).
        from opendmtq_host import cli
        moved = []
        for extra, replace, use_data in (([], False, False), (["--use-data"], False, True), (["--replace"], True, False)):
            moved.clear()
            with mock.patch.object(self.database, "run", lambda name, args: moved.append((name, args)) or 0), \
                    mock.patch.multiple(self.setup, opening=lambda: None, make_folders=lambda: None, leave_port_80=lambda: None,
                                        ensure_settings=lambda host: {}, settings=lambda: {}, setup_finished=lambda v: True,
                                        WINDOWS=False), \
                    mock.patch.object(self.setup, "summary", lambda values: None, create=True), \
                    mock.patch.object(cli.os, "geteuid", lambda: 1000, create=True):
                try:
                    cli.main(["setup", "--database", "mariadb://opendmtq@192.168.1.20/opendmtq", *extra])
                except SystemExit:
                    pass
            self.assertTrue(moved, extra)
            name, args = moved[0]
            self.assertEqual((name, args.url, args.replace, args.use_data),
                             ("db-move", "mariadb://opendmtq@192.168.1.20/opendmtq", replace, use_data))
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"), mock.patch.object(cli.os, "geteuid", lambda: 1000,
                                                                                      create=True):
            cli.main(["setup", "--database", "mariadb://x@h/n", "--use-data", "--replace"])

    def test_status_names_the_database(self):
        # DEP-304: status's Database line: SQLite's file, or the address without its password.
        said = []
        values = {"PUBLIC_HOST": "192.168.1.10:8791", "DATABASE_URL": "postgres://odq:secret@192.168.1.20/opendmtq"}
        with mock.patch.multiple(self.commands, settings=lambda: values, health=lambda v: None, say=said.append,
                                 tell=said.append, app_manifest=lambda: None, build_status=lambda: {}), \
                mock.patch.object(self.commands.look, "banner", lambda version: None):
            self.commands.cmd_status(None)
        line = next(s for s in said if "Database" in s)
        self.assertRegex(line, r"Database\s+postgres://odq@192\.168\.1\.20:5432/opendmtq$")
        self.assertNotIn("secret", " ".join(said))

    def test_a_start_notes_a_database_gone_and_status_says_it(self):
        # CLI-265: the host program's start (the host install, the Windows zip) with data/state/dmtq.db3 gone while the
        # server's backups are beside it: noted beside it for the admin pages (database-lost.json) before the runner makes
        # a new, empty one, and the window says it with the backup and the command that puts it back; status says the database is
        # missing in place of the file's description, and no "Players None" while the server answers without it (before,
        # it started on an empty database without a word, and status said "Players None").
        own_backup(os.path.join(self.data, "backups"))
        found = {"php": "php"}
        with mock.patch.multiple(self.folders, DATA=self.data):
            self.assertEqual(self.database.lost_at_start({"PUBLIC_HOST": "192.168.1.10:8791"}, found),
                             "opendmtq-server-backup-20261126-191900-stop.tar.gz")
            note = os.path.join(self.data, "state", "database-lost.json")
            with open(note, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["backup"], "opendmtq-server-backup-20261126-191900-stop.tar.gz")
            said = []
            values = {"PUBLIC_HOST": "192.168.1.10:8791"}
            answer = {"ok": False, "game_data": True, "songs": 3, "database": False, "players": None}
            with mock.patch.multiple(self.commands, settings=lambda: values, health=lambda v: answer, say=said.append,
                                     tell=said.append, app_manifest=lambda: None, build_status=lambda: {}), \
                    mock.patch.object(self.commands.look, "banner", lambda version: None):
                self.commands.cmd_status(None)
            joined = " ".join(" ".join(said).split())
            self.assertIn("Database missing: the newest backup, opendmtq-server-backup-20261126-191900-stop.tar.gz, holds "
                          "its data (./opendmtq restore opendmtq-server-backup-20261126-191900-stop.tar.gz puts it back)", joined)
            self.assertIn("Players not known: no database answers", joined)
            self.assertNotIn("None", joined)
            # With the file there again (a restore), nothing is lost.
            with open(self.sqlite, "wb") as f:
                f.write(game_database())
            self.assertIsNone(self.database.lost_at_start(values, found))
            # An empty one is none: a start makes a new database there.
            with open(self.sqlite, "wb"):
                pass
            self.assertEqual(self.database.lost_at_start(values, found), "opendmtq-server-backup-20261126-191900-stop.tar.gz")
        # The start looks before the runner makes the database, and says it in the window.
        source = read("host", "opendmtq_host", "server.py")
        self.assertLess(source.index("lost = lost_at_start(self.values, self.found)"),
                        source.index('[os.path.join(APP, "server", "game", "bin", "setup-db.php")],\n                           env=senv'))
        self.assertIn("the database %s was %s: the server starts with a new, empty one.", source)


    def test_a_start_waits_for_the_admin_pages_too(self):
        # DEP-375: `opendmtq start` says the server runs, with the admin pages' address, once these answer too: they come up
        # a moment after the game, and a sign-in sent at once got 503 on a slow computer. One whose admin pages do not come
        # says it after a short wait all the same, and a server that ended is not waited for.
        values = {"PUBLIC_HOST": "192.168.1.10:8791", "ADMIN_USER": "owner"}
        answers, order, clock = [False, False, True], [], [100.0]
        server = self.commands.wait_admin.__globals__

        def asked(v):
            order.append("asked")
            return answers.pop(0) if answers else False

        class Started:
            def poll(self):
                return None
        with mock.patch.multiple(self.commands, require_settings=lambda: values, leave_port_80=lambda: None,
                                 programs=lambda: {}, running_pid=lambda: None, check_folder=lambda: None, make_folders=lambda: None,
                                 wait_healthy=lambda v, gone=None: {"ok": True}, ok=order.append, say=lambda line: None,
                                 warn=lambda line: None, WINDOWS=False, version=lambda: "0.12.0"), \
                mock.patch.object(self.commands.subprocess, "Popen", lambda *a, **k: Started()), \
                mock.patch.object(self.commands.look, "banner", lambda version: None), \
                mock.patch.dict(server, admin_answers=asked,
                                time=mock.Mock(time=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))):
            self.assertEqual(self.commands.cmd_start(argparse.Namespace(cmd="start")), 0)
            self.assertEqual(order, ["asked"] * 3 + ["running: http://192.168.1.10:8791/"])
            self.assertFalse(self.commands.wait_admin(values, timeout=5))
            self.assertEqual(clock[0], 106.0)
            self.assertFalse(self.commands.wait_admin(values, gone=lambda: True))
            self.assertEqual(clock[0], 106.0)

    def test_the_sign_in_services_that_need_something_are_said(self):
        # What the Compose commands say, on a host install: the new redirect addresses after host, port and the setup's other
        # address, and in status the services that sign nobody in. Before the setup there is nothing to ask.
        asked = []

        def act(step, environ, what, at, args):
            asked.append((what, at["host"]))
            return {"ok": True, "items": [{"name": "Keycloak", "return_url": f"http://{at['host']}/opendmtq/sso/callback/keycloak", "says": "nobody can sign in now."}]}
        values, said = {"PUBLIC_HOST": "192.168.1.10:8791", "LISTEN_PORT": "8791"}, []
        answer = {"ok": True, "game_data": True, "songs": 3, "database": True, "players": 0}
        say = lambda msg="", *rest: said.append(msg)
        with mock.patch.object(self.database.db.InProcess, "run", lambda me, *a: act(*a)), mock.patch.object(self.database.HostPlace, "fetch", lambda *a, **k: (0, "")), \
                mock.patch.multiple(self.database, settings=lambda: values, say=say, warn=say), \
                mock.patch.multiple(self.commands, settings=lambda: dict(values), require_settings=lambda: dict(values), health=lambda v: answer, say=say, tell=say, warn=say, ok=say,
                                    app_manifest=lambda: None, build_status=lambda: {}, running_pid=lambda: None), \
                mock.patch.object(self.commands.env, "save", lambda path, updates: values.update(updates)), mock.patch.object(self.commands.env, "drop", lambda *a: None), \
                mock.patch("opendmtq_host.settings.bindable", lambda port: True), mock.patch.object(self.commands.look, "banner", lambda version: None):
            for run, host in ((lambda: self.commands.cmd_host(argparse.Namespace(address="192.168.1.20")), "192.168.1.20:8791"),
                              (lambda: self.commands.cmd_port(argparse.Namespace(port=8793)), "192.168.1.20:8793")):
                del said[:], asked[:]
                self.assertEqual(run(), 0)
                self.assertEqual(asked, [("moved", host)])
                self.assertRegex("\n".join(said), rf"registered there, people can sign in with it again:\n.*Keycloak +http://{re.escape(host)}/opendmtq/sso/callback/keycloak")
            # The address it has already: nothing changed, nothing said.
            del asked[:]
            self.commands.cmd_host(argparse.Namespace(address="192.168.1.20"))
            self.assertEqual(asked, [])
            del said[:]
            self.commands.cmd_status(None)
            self.assertEqual(asked, [("attention", "192.168.1.20:8793")])
            self.assertRegex("\n".join(said), r"Sign-in +Keycloak: nobody can sign in now\.")
            values.clear()
            del asked[:]
            with self.assertRaises(SystemExit):
                self.commands.cmd_status(None)
            self.assertEqual(asked, [])

    def test_a_move_waiting_for_the_next_start(self):
        # The port changed and the server still on the one before: status, the steps of the sign-in services and the move taken back
        # ask it where it is (before: not running, the new address to be registered already, and its own port "taken by another
        # program").
        from opendmtq_host import server
        values = {"PUBLIC_HOST": "192.168.1.10:8793", "LISTEN_PORT": "8793"}
        run, asked, said = os.path.join(self.root, "run"), [], []
        os.makedirs(run)

        def urlopen(request, timeout=None):
            asked.append(getattr(request, "full_url", request))
            raise OSError
        say = lambda msg="", *rest: said.append(msg)
        with mock.patch.multiple(server, RUN=run, running_pid=lambda: 4242), mock.patch("urllib.request.urlopen", urlopen), \
                mock.patch.multiple(self.database, settings=lambda: values), \
                mock.patch.multiple(self.commands, require_settings=lambda: dict(values), settings=lambda: dict(values), say=say, tell=say, warn=say, ok=say), \
                mock.patch.object(self.commands.env, "save", lambda path, updates: values.update(updates)), mock.patch.object(self.commands.env, "drop", lambda *a: None), \
                mock.patch("opendmtq_host.settings.bindable", lambda port, address="0.0.0.0": False):
            self.assertIsNone(server.running_port())
            server.note_port({"LISTEN_PORT": "8791"})
            self.assertIsNone(server.health(values))
            self.database.HostPlace().fetch("/opendmtq/health.php")
            self.assertEqual(asked, ["http://127.0.0.1:8791/opendmtq/health.php"] * 2)
            self.assertEqual(self.commands.cmd_port(argparse.Namespace(port=8791)), 0)
            self.assertIn("the server stays on port 8791: http://192.168.1.10:8791/", said)
            self.assertEqual((values["PUBLIC_HOST"], values["LISTEN_PORT"]), ("192.168.1.10:8791", "8791"))
            # Once it has stopped, the port .env names.
            with mock.patch.object(server, "running_pid", lambda: None):
                self.assertIsNone(server.running_port())

    def test_a_backup_put_back_at_the_command_line(self):
        # With what there was before, what did not come with it and the signing key said, and a running server started again (before: a
        # host install had no restore, and with its database damaged the pages that have one were down).
        os.makedirs(os.path.join(self.data, "backups"))
        name = "opendmtq-server-backup-20261126-191900-stop.tar.gz"
        path = os.path.join(self.data, "backups", name)
        with open(path, "wb") as f:
            f.write(b"x")
        came = {"done": True, "saved": "opendmtq-server-backup-20261203-120000-before-restore.tar.gz", "kept": None, "missing": False, "key": "same",
                "known": {"accounts_left": 2, "providers_left": [], "providers_named": [], "secrets": [{"name": "Keycloak", "kind": "oidc"}]}}

        def restored(answer, running=None, raw=None, **args):
            """The command with the tool's answer: (exit status, what it said, the tool's arguments, whether it restarted)."""
            said, asked, restarts = [], [], []
            say = lambda msg="", *rest: said.append(msg)

            def die(msg, code=1):
                said.append(msg)
                raise SystemExit(code)

            def lines(module, *words, values, found):
                asked.append((module, *words))
                return subprocess.CompletedProcess(words, 0, "a line of the tool's\n" + (json.dumps(answer) if raw is None else raw) + "\n", "its last words\n")
            with mock.patch.multiple(self.commands, require_settings=lambda: {}, programs=lambda: {}, make_folders=lambda: None, tool_lines=lines, DATA=self.data, ROOT=self.root,
                                     running_pid=lambda: running, restart_running=lambda values: restarts.append(True), say=say, ok=say, warn=say, die=die):
                try:
                    code = self.commands.cmd_restore(argparse.Namespace(**{"name": name, "with_key": False, "key_only": False, **args}))
                except SystemExit as e:
                    code = e.code
            return code, said, asked, bool(restarts)

        code, said, asked, restarted = restored(came)
        self.assertEqual((code, asked, restarted), (0, [("restore", path)], False))
        self.assertEqual(said[:2], ["the state before it is kept as the backup opendmtq-server-backup-20261203-120000-before-restore.tar.gz", f"restored {name}"])
        self.assertIn("2 accounts", said[2])
        self.assertIn("./opendmtq delete-data database, then the restore again", said[2])
        self.assertIn('./opendmtq signin change "Keycloak" --client-secret-file -', said[3])
        # A running server takes it at once.
        self.assertEqual(restored(came, running=4242)[3], True)
        # A damaged database before it, and another server's key.
        nothing = {"accounts_left": 0, "providers_left": [], "providers_named": [], "secrets": []}
        code, said, _, _ = restored(dict(came, saved=None, kept="dmtq.db3.damaged-20261203-120000", key="other", known=nothing))
        self.assertEqual(said[0], "the damaged database before it is kept as dmtq.db3.damaged-20261203-120000, beside the one in use. "
                                  "The accounts, API tokens and webhooks are the backup's")
        self.assertIn(f"./opendmtq restore {name} --key-only puts it in place", said[-2])
        # What comes next, the server being stopped.
        self.assertEqual(said[-1], "./opendmtq start starts the server with it")
        code, said, asked, _ = restored(dict(came, key="restored", key_kept=os.path.join(self.data, "apk", "keystore-before-1"), known=nothing), with_key=True)
        self.assertEqual((asked, said[1:]), ([("restore", path, "--with-key")], [f"restored {name} and its signing key", "the key in place before it is kept in "
                         + os.path.join("data", "apk", "keystore-before-1"), "./opendmtq start starts the server with it and builds the app with that key"]))
        code, said, asked, _ = restored({"done": True, "key": "restored", "key_kept": None}, key_only=True)
        self.assertEqual((asked, said[0]), ([("restore", path, "--key-only")], f"the signing key of {name} is in place; the database and the rest stay as they were"))
        # Not put back: why, and nothing started again.
        for answer, raw, words in (({"done": False, "why": "Not restored: that archive changed."}, None, "Not restored: that archive changed."),
                                   ({}, "Traceback", "the backup could not be restored: its last words")):
            self.assertEqual(restored(answer, running=4242, raw=raw)[::3] + (restored(answer, raw=raw)[1],), (1, False, [words]))
        # A path, and a name that is none.
        self.assertEqual(restored(came, name=path)[2], [("restore", path)])
        code, said, asked, _ = restored(came, name="none.tar.gz")
        self.assertEqual((code, said, asked), (1, ["no such backup: none.tar.gz (./opendmtq backups lists them)"], []))

    def test_an_older_releases_file_is_kept_and_a_damaged_one_names_its_way_back(self):
        # What a start says of its SQLite file before and after the migrations' run.
        from opendmtq_tools.data import schema as data_schema
        values, found, backups = {"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": "php"}, os.path.join(self.data, "backups")
        with mock.patch.multiple(self.folders, DATA=self.data):
            # No file yet, and one at this release's tables: nothing to keep.
            self.assertEqual(self.database.before_start(values, found), {"damaged": None, "kept": "", "why": ""})
            schema = data_schema.Schema.load()
            con = sqlite3.connect(self.sqlite)
            for statement in schema.create("sqlite"):
                con.execute(statement)
            con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, '0.13.0: x', 1, 'x')", (schema.version,))
            con.commit()
            self.assertEqual(self.database.before_start(values, found), {"damaged": None, "kept": "", "why": ""})
            con.execute("UPDATE OdqSchema SET version = version - 1, name = '0.12.0: x'")
            con.commit()
            con.close()
            looked = self.database.before_start(values, found)
            kept = looked["kept"]
            self.assertEqual((looked["damaged"], looked["why"]), (None, ""))
            self.assertRegex(kept, r"^opendmtq-server-backup-\d{8}-\d{6}-update-from-0\.12\.0\.tar\.gz$")
            self.assertEqual(os.listdir(backups), [kept])
            # It cannot be written: said, and the start goes on.
            os.remove(os.path.join(backups, kept))
            with mock.patch("opendmtq_tools.server_data.backup", side_effect=OSError(28, "No space left on device")):
                self.assertEqual(self.database.before_start(values, found)["why"], "the disk is full")
            with open(self.sqlite, "r+b") as f:
                f.write(b"\0" * 4096)
            self.assertEqual(self.database.before_start(values, found), {"damaged": ("file is not a database", ""), "kept": "", "why": ""})
            own_backup(backups)
            # One that puts nothing back is not the newest: what it would be restored from is another.
            with open(os.path.join(backups, "opendmtq-server-backup-20261127-191900-stop.tar.gz"), "wb") as f:
                f.write(b"x")
            self.assertEqual(self.database.before_start(values, found)["damaged"],
                             ("file is not a database", "opendmtq-server-backup-20261126-191900-stop.tar.gz"))

    def test_a_lost_database_is_said_at_the_terminals_start_and_status(self):
        # CLI-271: after a start found data/state/dmtq.db3 gone and went on with a new, empty one (its note beside it),
        # `opendmtq start` and `opendmtq status` say so in the terminal, with the backup that holds the data from before
        # or that none is here, until the note goes (before: "ok running" alone, the loss in host.log; status said
        # nothing once the new file was there).
        backups = os.path.join(self.data, "backups")
        os.makedirs(backups)
        backup = "opendmtq-server-backup-20261126-191900-stop.tar.gz"
        with open(os.path.join(backups, backup), "wb") as f:
            f.write(b"x")
        with open(self.sqlite, "wb") as f:
            f.write(b"")
        values = {"PUBLIC_HOST": "192.168.1.10:8791", "ADMIN_USER": "owner"}

        def start(said):
            class Started:
                def poll(self):
                    return None
            with mock.patch.multiple(self.commands, require_settings=lambda: values, leave_port_80=lambda: None,
                                     programs=lambda: {}, running_pid=lambda: None, check_folder=lambda: None, make_folders=lambda: None,
                                     wait_healthy=lambda v, gone=None: {"ok": True},
                                     wait_admin=lambda v, gone=None: True, ok=said.append, say=said.append,
                                     warn=said.append, WINDOWS=False, version=lambda: "0.12.0"), \
                    mock.patch.object(self.commands.subprocess, "Popen", lambda *a, **k: Started()), \
                    mock.patch.object(self.commands.look, "banner", lambda version: None):
                return self.commands.cmd_start(argparse.Namespace(cmd="start"))

        def status(said):
            answer = {"ok": True, "game_data": True, "songs": 3, "database": True, "players": 0}
            with mock.patch.multiple(self.commands, settings=lambda: values, health=lambda v: answer, say=said.append,
                                     tell=said.append, warn=said.append, app_manifest=lambda: None, build_status=lambda: {}), \
                    mock.patch.object(self.commands.look, "banner", lambda version: None):
                return self.commands.cmd_status(None)

        # No note: nothing said of it.
        said = []
        self.assertEqual(start(said), 0)
        self.assertNotIn("gone", " ".join(said))
        for named, back in ((backup, f"the newest backup then, {backup}, holds the data from before: ./opendmtq restore "
                                     f"{backup} puts it back"),
                            ("", "no backup of this server's is here to bring the data back: Go on with the new "
                                 "database, on the admin pages' Status page, ends this note")):
            with open(os.path.join(self.data, "state", "database-lost.json"), "w", encoding="utf-8") as f:
                json.dump({"at": 1764152340, "backup": named, "empty": True}, f)
            for run in (start, status):
                said = []
                self.assertEqual(run(said), 0)
                joined = " ".join(str(s) for s in said)
                self.assertRegex(joined, r"the database was gone at the start of \d{4}-\d\d-\d\d \d\d:\d\d, so the server runs "
                                         r"on a new, empty one; " + re.escape(back), run.__name__)

class InstallTest(unittest.TestCase):
    def test_the_install_brings_the_drivers(self):
        # DEP-305: PHP's PDO drivers and Python's, and the cache's client, in the system's packages; Debian 12's and Ubuntu
        # 22.04's newer pg8000 from host/requirements-db.txt by its hashes; macOS's from PyPI. SSO-060: the sign-in
        # providers' libraries among them, and in the closed network's guide and the tools image.
        install = read("host", "install.sh")
        packages = re.search(r"^APT_PACKAGES=\((.*?)^\)", install, re.S | re.M).group(1).split()
        # python3-dateutil too: the newer pg8000 needs it, and Debian 12's own pg8000 does not bring it.
        for package in ("php-sqlite3", "php-mysql", "php-pgsql", "python3-pymysql", "python3-pg8000", "python3-dateutil",
                        "python3-redis", "python3-jwt", "python3-cryptography", "python3-ldap3"):
            self.assertIn(package, packages)
        for package in ("python3-jwt", "python3-cryptography", "python3-ldap3"):
            self.assertIn(package, read("tools", "Dockerfile"))
        # What the guide fetches on a computer with internet is what the install asks for.
        guide = re.search(r"--download-only .*?xz-utils", read("docs", "closed-network.md"), re.S).group(0)
        self.assertEqual(sorted(set(packages) - set(guide.split())), [])
        # The pinned lists by their hashes, from PyPI or the folder carried in: the database's where the system's pg8000
        # is too old, the cache's where its redis-py is (Ubuntu 22.04's 3.5.3).
        self.assertIn('--require-hashes -r "$REPO/host/$1"', install)
        self.assertIn('--no-index --find-links "$KIT/wheels"', install)
        self.assertIn('if ! has_python_library pg8000 "$PG8000_OLDEST"; then\n    pinned requirements-db.txt', install)
        self.assertIn('if ! has_python_library redis "$REDIS_OLDEST"; then\n    pinned requirements-cache.txt', install)
        self.assertIn('"PyMySQL>=1.0" "pg8000>=1.30" "redis>=4.3" "PyJWT>=2.10.1" "cryptography>=43" "ldap3>=2.9"', install)
        wanted = [line for line in read("host", "requirements-db.txt").splitlines() if line and not line.startswith("#")]
        self.assertEqual([line.split("==")[0] for line in wanted], ["asn1crypto", "pg8000", "scramp"])
        # Each pinned by its hash.
        for line in wanted:
            self.assertRegex(line, r"^[a-z0-9-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$")

    def test_the_kit_guide_names_the_wheels(self):
        # DEP-305: the folder carried in has them for Debian 12 and Ubuntu 22.04 (docs/closed-network.md).
        guide = read("docs", "closed-network.md")
        self.assertIn("pip download --no-deps --require-hashes -r host/requirements-db.txt -r host/requirements-cache.txt "
                      "-d kit/wheels", guide)


class WindowsBundleTest(HostCase):
    def test_php_loads_every_driver_and_openssl(self):
        # DEP-307: the bundle's php.ini loads PDO's drivers for SQLite (every database the data layer opens goes through
        # PDO: without it 0.12.0 would not start on SQLite either), MySQL and MariaDB, PostgreSQL, and OpenSSL for TLS;
        # build.sh brings their DLLs and what they need (libpq, OpenSSL's two), and the licences of what the zip brings.
        ini = self.database_ini()
        for extension in ("sqlite3", "pdo_sqlite", "pdo_mysql", "pdo_pgsql", "openssl", "mbstring"):
            self.assertIn(f"extension = {extension}", ini)
        build = read("host", "windows", "build.sh")
        for name in ("php-win.exe", "libpq.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll", "readme-redist-bins.txt",
                     "php_pdo_sqlite.dll", "php_pdo_mysql.dll", "php_pdo_pgsql.dll", "php_openssl.dll"):
            self.assertIn(name, build)
        self.assertIn("PostgreSQL License", build)

    def database_ini(self):
        """The php.ini the bundle writes at every start."""
        from opendmtq_host import apache
        return apache.php_ini({}, {"phpext": "C:/OpenDMTQ/runtime/php/ext"})

    def test_the_drivers_wheels_are_pinned_alike(self):
        # DEP-307: the embedded Python's drivers (PyMySQL, pg8000 and what it needs, redis), pure Python, by their hashes;
        # the host install's list names the same packages, asn1crypto the same file.
        windows = read("host", "windows", "requirements.txt").splitlines()
        names = [line.split("==")[0] for line in windows if line and not line.startswith("#")]
        for name in ("pymysql", "pg8000", "scramp", "asn1crypto", "python-dateutil", "tzdata", "redis"):
            self.assertIn(name, names)
        self.assertEqual(names, sorted(names, key=str.lower))
        host = [line for line in read("host", "requirements-db.txt").splitlines() if line and not line.startswith("#")]
        for line in host:
            self.assertIn(line.split("==")[0], names)
        self.assertIn(next(line for line in host if line.startswith("asn1crypto==")), windows)
        # The cache's tests pin the same redis.
        self.assertIn(read("tests", "cache", "py", "requirements.txt").strip(), windows)

    def test_the_sign_in_libraries_are_pinned(self):
        # SSO-061: the embedded Python's libraries for signing in through a provider, each by its hash: PyJWT, cryptography
        # with the cffi its compiled part needs, ldap3 with pyasn1; their licences named in the bundle's notices.
        windows = read("host", "windows", "requirements.txt").splitlines()
        pins = {line.split("==")[0]: line for line in windows if line and not line.startswith("#")}
        for name in ("pyjwt", "cryptography", "cffi", "ldap3", "pyasn1"):
            self.assertRegex(pins.get(name, ""), r"^[a-z0-9-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$", name)
        self.assertIn("GNU LGPL 3", read("host", "windows", "build.sh"))
        notices = read("docs", "THIRD_PARTY_NOTICES.md")
        for name in ("PyJWT", "cryptography", "cffi", "ldap3", "pyasn1"):
            self.assertIn(name, notices)

    def test_the_host_installs_drivers_install_on_every_python_it_takes(self):
        # DEP-361: the host install takes Python 3.9 and newer (Ubuntu 22.04 has 3.10); scramp 1.5.0 and the pg8000
        # 1.31.6 that asks for it install on 3.11 and newer only (their PyPI metadata, Requires-Python), so the host's
        # list holds the newest pair that installs on 3.9: pg8000 1.31.5 (scramp>=1.4.5) and scramp 1.4.6 (before: pip found
        # no scramp 1.5.0 on Ubuntu 22.04, after apt had installed some 120 packages). The Windows bundle (Python 3.12)
        # keeps its newer pair. One list for every Python: the closed network's kit downloads it on any computer.
        pins = dict(line.split(" ")[0].split("==") for line in read("host", "requirements-db.txt").splitlines()
                    if line and not line.startswith("#"))
        self.assertEqual(pins, {"asn1crypto": "1.5.1", "pg8000": "1.31.5", "scramp": "1.4.6"})
        self.assertNotIn("python_version", read("host", "requirements-db.txt"))
        install = read("host", "install.sh")
        self.assertIn("PYTHON_OLDEST=3.9", install)
        # The cache's client where the system's is older than 4.3: redis-py 6.4.0 (Python 3.9 and newer; 8.2, the Windows
        # bundle's, needs 3.11) and the async-timeout it imports below Python 3.11.3, by their hashes.
        cache = dict(line.split(" ")[0].split("==") for line in read("host", "requirements-cache.txt").splitlines()
                     if line and not line.startswith("#"))
        self.assertEqual(cache, {"async-timeout": "5.0.1", "redis": "6.4.0"})
        for line in read("host", "requirements-cache.txt").splitlines():
            if line and not line.startswith("#"):
                self.assertRegex(line, r"^[a-z0-9-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$")
        self.assertIn("REDIS_OLDEST=4.3", install)

    def test_a_move_with_the_window_closed_writes_the_bundles_ini_first(self):
        # DEP-307: the move's migrations run the bundle's PHP with its php.ini, which only a start wrote: before the first
        # start (or with the window closed since an update) it is written as this release makes it, its drivers loaded.
        run = os.path.join(self.root, "run")
        os.makedirs(run)
        found = {"php": "C:/B/runtime/php/php.exe", "phpext": "C:/B/runtime/php/ext", "phpini": run}
        ran = []
        from opendmtq_host import folders
        # Windows' code page for programs that are not Unicode, as a Western Windows has it (Python's "mbcs" is Windows'
        # own): php.ini is written in it (apache.php_ini_bytes).
        with mock.patch.multiple(self.database, WINDOWS=True), mock.patch("opendmtq_host.programs.programs", lambda: found), \
                mock.patch.multiple(folders, WINDOWS=True, RUN=run, make_folders=lambda: None), \
                mock.patch("opendmtq_host.apache.CODE_PAGE", "cp1252"), \
                mock.patch.object(self.database.subprocess, "run",
                                  lambda cmd, **k: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")):
            code, _ = self.database.HostPlace().migrate({"DATABASE_URL": "postgres://odq@192.168.1.20/opendmtq"},
                                                        ["--migrate-only"])
        self.assertEqual(code, 0)
        with open(os.path.join(run, "php.ini"), encoding="utf-8") as f:
            self.assertIn("extension = pdo_pgsql", f.read())
        self.assertEqual(ran[0][:3], ["C:/B/runtime/php/php.exe", "-c", os.path.join(run, "php.ini")])
        self.assertEqual(ran[0][-1], "--migrate-only")

    def test_the_figures_reader_runs_without_a_window_and_with_the_bundles_ini(self):
        # DEP-308: Apache's log of every request piped to the figures' reader (metrics.php --log), in the image's format;
        # on Windows the windowless php-win.exe with the bundle's php.ini, and PHPRC for the PHP it starts in turn.
        from opendmtq_host import apache
        found = {"php": "/usr/bin/php", "modules": "/m", "mime": "/etc/mime.types", "rotatelogs": "/usr/bin/rotatelogs",
                 "phpmod": "/m/libphp.so"}
        conf = apache.httpd_conf({"PUBLIC_HOST": "192.168.1.10:8791"}, found)
        self.assertIn('LogFormat "%>s\\t%B\\t%D\\t%m\\t%R\\t%{Content-Type}o\\t%{odq_metrics}n\\t%U" opendmtq-metrics', conf)
        self.assertRegex(conf, r'CustomLog "\|\\"/usr/bin/php\\" \\".*/server/game/src/data/metrics.php\\" --log" '
                               r'opendmtq-metrics\n')
        # The same format as the one the figures' tests run under Apache (the image's hook, tests/metrics/apache).
        self.assertIn(apache.METRICS_FORMAT, read("tests", "metrics", "apache", "site.conf"))
        with mock.patch.object(apache, "WINDOWS", True):
            pipe = apache.metrics_pipe({"php": "C:/B/runtime/php/php.exe", "phpwin": "C:/B/runtime/php/php-win.exe",
                                        "phpini": "C:/B/.host/run"})
        self.assertTrue(pipe.startswith('"|\\"C:/B/runtime/php/php-win.exe\\" -c \\"C:/B/.host/run/php.ini\\" '), pipe)
        with mock.patch.multiple(self.folders, WINDOWS=True, BUNDLE="C:/B", RUN="C:/B/.host/run"):
            self.assertEqual(self.folders.server_env({"PUBLIC_HOST": "192.168.1.10:8791"}, {})["PHPRC"], "C:/B/.host/run")

    def test_the_logs_for_a_collector_beside_the_ones_the_pages_read(self):
        # MON-064: LOG_FORMAT=json on a host install and the Windows zip: the requests also as JSON lines in access.jsonl
        # (the image's reader, logs.php --access, writing the file itself), access.log in Apache's combined lines as
        # always (the admin pages' Logs page reads it); Apache's and PHP's lines through logs.php --error into server.log
        # as always and server.jsonl beside it. LOG_LEVEL as in the image: debug Apache's informative lines and every
        # request, warning the requests answered 500 and above and none of PHP's notices.
        from opendmtq_host import apache
        found = {"php": "/usr/bin/php", "modules": "/m", "mime": "/etc/mime.types", "rotatelogs": "/usr/bin/rotatelogs",
                 "phpmod": "/m/libphp.so"}
        values = {"PUBLIC_HOST": "192.168.1.10:8791"}
        text = apache.httpd_conf(values, found, ("text", "info"))
        self.assertNotIn("logs.php", text)
        self.assertRegex(text, r'CustomLog "\|\\"/usr/bin/rotatelogs\\" -n 3 \\".*/access.log\\" 10M" combined env=!nolog\n')
        self.assertRegex(text, r'ErrorLog "\|\\"/usr/bin/rotatelogs\\" -n 3 \\".*/server.log\\" 10M"\n')
        self.assertIn("LogLevel warn\n", text)
        json_info = apache.httpd_conf(values, found, ("json", "info"))
        self.assertRegex(json_info, r'CustomLog "\|\\"/usr/bin/rotatelogs\\" -n 3 \\".*/access.log\\" 10M" combined env=!nolog\n')
        self.assertRegex(json_info, r'CustomLog "\|\\"/usr/bin/php\\" \\".*/server/game/src/data/logs.php\\" --access --to '
                                    r'\\".*/access.jsonl\\" --files 3 --bytes 10485760" opendmtq-json env=!nolog\n')
        self.assertRegex(json_info, r'ErrorLog "\|\\"/usr/bin/php\\" \\".*/logs.php\\" --error --to \\".*/server.log\\" ')
        self.assertIn(apache.JSON_FORMAT, json_info)
        # The JSON lines' format is the image's own (logs.php's reader takes no other).
        self.assertIn(apache.JSON_FORMAT.split('"')[1], read("server", "game", "src", "data", "logs.php").replace("\\\\t", "\\t"))
        debug = apache.httpd_conf(values, found, ("json", "debug"))
        self.assertIn("LogLevel info\n", debug)
        self.assertRegex(debug, r'--access --to \\".*/access.jsonl\\" --files 3 --bytes 10485760" opendmtq-json env=!unlogged\n')
        warning = apache.httpd_conf(values, found, ("json", "warning"))
        self.assertIn('opendmtq-json "expr=%{REQUEST_STATUS} >= 500 && -z reqenv(\'unlogged\')"\n', warning)
        # The way back from a sign-in service, whose address has a one-time code, in none of them (and the image's the same).
        self.assertIn('SetEnvIf Request_URI "^/opendmtq/sso/callback" nolog unlogged\n', text)
        self.assertIn('SetEnvIf Request_URI "^/opendmtq/sso/callback" nolog liveview unlogged\n', read("server", "apache", "opendmtq.conf"))
        self.assertIn("&& -z reqenv(\\'unlogged\\')", read("server", "game", "src", "data", "logs.php"))
        self.assertIn(f"php_admin_value error_reporting {apache.QUIET_PHP}\n", warning)
        # Windows: the bundle's windowless php-win.exe with its php.ini, as the figures' reader.
        with mock.patch.object(apache, "WINDOWS", True):
            pipe = apache.logs_pipe({"php": "C:/B/runtime/php/php.exe", "phpwin": "C:/B/runtime/php/php-win.exe",
                                     "phpini": "C:/B/.host/run"}, "--access", "access.jsonl")
        self.assertTrue(pipe.startswith('"|\\"C:/B/runtime/php/php-win.exe\\" -c \\"C:/B/.host/run/php.ini\\" '), pipe)

    def test_the_log_settings_are_read_as_the_image_reads_them(self):
        # MON-064: what logs.php --settings says (the environment, .env, else the admin pages' own); a database that did
        # not answer changes nothing for the running server's watch, and the start takes the defaults then.
        from opendmtq_host import apache
        answers = {"json debug\n": ("json", "debug")}
        for said, want in answers.items():
            with mock.patch.object(apache.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, said, "")):
                self.assertEqual(apache.log_settings({"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": "/usr/bin/php"}), want)
        with mock.patch.object(apache.subprocess, "run", return_value=subprocess.CompletedProcess([], 3, "", "")):
            self.assertIsNone(apache.log_settings({"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": "/usr/bin/php"}, strict=True))
            self.assertEqual(apache.log_settings({"PUBLIC_HOST": "192.168.1.10:8791"}, {"php": "/usr/bin/php"}), ("text", "info"))

    def test_a_number_an_earlier_run_left_is_not_a_running_server(self):
        # A PC switched off at the wall leaves host.pid, and Windows may have given its number to any program since: another, or a command
        # of this program's own, which `stop` would end itself by.
        server = self.server
        python = os.path.join(self.root, "runtime", "python", "python.exe")
        os.makedirs(os.path.dirname(python))
        with open(os.path.join(self.root, "host.pid"), "w", encoding="ascii") as f:
            f.write("4321")
        pythonw = os.path.join(self.root, "runtime", "python", "pythonw.exe")
        host = f'"{python}" -I -X utf8 "{os.path.join(self.root, "app", "host", "opendmtq_host")}" '
        for runs, command, want in ((python, host, 4321), (pythonw, host, 4321), (python, host + "setup --songs", 4321), (python, host + "run", 4321),
                                    (python, host + "stop", None), (python, host + "import C:/game", None),
                                    (python, f'"{python}" -I -m opendmtq_tools.builder', None),
                                    # A Windows that does not tell a command line: the program alone.
                                    (python, "", 4321),
                                    (os.path.join(self.root, "notepad.exe"), "notepad.exe", None),
                                    ("C:/Windows/System32/services.exe", "", None), ("", "", None)):
            with self.subTest(f"{runs} {command}"), mock.patch.multiple(server, WINDOWS=True, RUN=self.root), \
                    mock.patch.object(server.ports, "program_of", lambda pid, runs=runs: runs), \
                    mock.patch.object(server.ports, "command_of", lambda pid, command=command: command), \
                    mock.patch.object(server.sys, "executable", python):
                self.assertEqual(server.running_pid(), want)
                # This command's own number is never the server's, whatever it runs.
                with mock.patch.object(server.os, "getpid", lambda: 4321):
                    self.assertIsNone(server.running_pid())

    def test_the_server_is_told_from_this_programs_other_commands(self):
        # The same on Linux and macOS, where a killed server's number comes round within days.
        server = self.server
        here, python = server.HERE, "/usr/bin/python3"
        with open(os.path.join(self.root, "host.pid"), "w", encoding="ascii") as f:
            f.write("4321")
        with tempfile.TemporaryDirectory() as tmp:
            other = os.path.join(tmp, "opendmtq_host")
            os.mkdir(other)
            for command, want in ((f"{python} -X utf8 {here} run --log-to-file", 4321), (f"{python} -I {here} run", 4321),
                                  ("/Library/Open DMTQ/.host/venv/bin/python3 -X utf8 /Library/Open DMTQ/host/opendmtq_host run", 4321),
                                  (f"{python} {here} start", None), (f"{python} {here} status", None), (f"{python} {here}", None),
                                  (f"{python} {other} run", None), (f"vim {here}/server.py", None), (f"grep -r run {here}", None), ("", None)):
                with self.subTest(command), mock.patch.multiple(server, WINDOWS=False, RUN=self.root, command_of=lambda pid, command=command: command):
                    self.assertEqual(server.running_pid(), want)
                    with mock.patch.object(server.os, "getpid", lambda: 4321):
                        self.assertIsNone(server.running_pid())

    def test_a_change_of_the_log_settings_restarts_apache_gracefully(self):
        # MON-064: the running server looks again every ten seconds: a change writes Apache's configuration again and
        # restarts Apache gracefully (Linux and macOS: its signal; Windows: httpd -k restart); none, nothing.
        server = self.server
        s = server.Server.__new__(server.Server)
        s.values, s.found, s.logs = {"PUBLIC_HOST": "192.168.1.10:8791"}, {"httpd": "/usr/sbin/apache2"}, ("text", "info")
        s.procs = {"apache": mock.Mock(pid=4321, poll=lambda: None)}
        written, killed, ran = [], [], []
        with mock.patch.object(server, "log_settings", return_value=("json", "info")), \
                mock.patch.object(server, "write_configs", lambda v, f, logs=None: written.append(logs) or "/run/httpd.conf"), \
                mock.patch.object(server.os, "kill", lambda pid, sig: killed.append((pid, sig))), \
                mock.patch.object(server, "WINDOWS", False):
            s.follow_logs()
            s.follow_logs()
        self.assertEqual((written, killed, s.logs), ([("json", "info")], [(4321, server.signal.SIGUSR1)], ("json", "info")))
        s.logs = ("json", "info")
        with mock.patch.object(server, "log_settings", return_value=("text", "info")), \
                mock.patch.object(server, "write_configs", lambda v, f, logs=None: "C:/B/.host/run/httpd.conf"), \
                mock.patch.object(server, "windows_restart_event", lambda pid: ran.append(pid) or True), \
                mock.patch.object(server, "WINDOWS", True):
            s.follow_logs()
        # Windows: Apache's own restart event, set for its parent (mpm_winnt's ap<pid>_restart).
        self.assertEqual(ran, [4321])
        # Where the event cannot be set: Apache stopped and started again on the new configuration.
        s.logs, started = ("json", "info"), []
        with mock.patch.object(server, "log_settings", return_value=("text", "info")), \
                mock.patch.object(server, "write_configs", lambda v, f, logs=None: "C:/B/.host/run/httpd.conf"), \
                mock.patch.object(server, "windows_restart_event", lambda pid: False), \
                mock.patch.object(server, "stop_process", lambda p, name, **k: started.append(("stop", name))), \
                mock.patch.object(server, "spawn", lambda cmd, e, log: started.append(("start", cmd[0])) or mock.Mock(pid=5)), \
                mock.patch.object(s, "commands", lambda: {"apache": (["httpd.exe"], {})}, create=True), \
                mock.patch.object(s, "note_children", lambda: None, create=True), \
                mock.patch.object(server, "WINDOWS", True):
            s.log = None
            s.follow_logs()
        self.assertEqual(started, [("stop", "apache"), ("start", "httpd.exe")])
        # A database that did not answer: nothing changes.
        with mock.patch.object(server, "log_settings", return_value=None), \
                mock.patch.object(server, "write_configs", lambda *a, **k: self.fail("written")):
            s.follow_logs()


if __name__ == "__main__":
    unittest.main()
