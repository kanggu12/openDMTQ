"""Tests for what the server's parts share through its database instead of files (shared.py) and for the worker
(worker.py): one worker at a time by its lease, a turn that fails tried again and said once, the clean-up where the
runner cannot run, the readiness; the leases of the songs, the builds and a restore; the values shown once; the
throttle's tries; the guards the site's writes share (SVC-040 to SVC-049).

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from tests import admin_db
from tests.test_admin import HAVE_FLASK, Install
from tests.test_data_common import MADE, backend_settings, empty_tables, make_schema, schema_or_skip

if HAVE_FLASK:
    from opendmtq_tools import admin, shared, worker
    from opendmtq_tools.data import db as dbm


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LeaseTest(unittest.TestCase):
    """SVC-040: a lease has one holder at a time, renewed by it, given back by it, taken over once its time ran out."""

    def test_one_holder_at_a_time_and_its_time_runs_out(self):
        with Install():
            with admin.core.db() as con:
                self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))
                # Another holder waits; the holder renews.
                self.assertFalse(shared.take_lease(con, "worker", 30, holder="b"))
                self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))
                self.assertEqual(shared.lease_holder(con, "worker")[0], "a")
                # Its time run out (a holder that stopped): the next takes it.
                con.execute("UPDATE Lease SET until = ? WHERE name = 'worker'", (int(time.time()) - 1,))
                self.assertIsNone(shared.lease_holder(con, "worker"))
                self.assertTrue(shared.take_lease(con, "worker", 30, holder="b"))
                # Given back by its holder alone.
                self.assertFalse(shared.give_back(con, "worker", holder="a"))
                self.assertTrue(shared.give_back(con, "worker", holder="b"))
                self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))

    def test_two_takers_at_once_one_gets_it(self):
        # Eight threads of two processes' worth at the same moment: exactly one holder.
        with Install():
            won, start = [], threading.Barrier(8)

            def take(name):
                start.wait()
                with admin.core.db() as con:
                    if shared.take_lease(con, "build", 30, holder=name):
                        won.append(name)

            threads = [threading.Thread(target=take, args=(f"h{i}",)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(won), 1, won)

    def test_a_restore_holds_the_lease_and_a_backup_beside_it_is_refused(self):
        # SVC-041: the restore's lock is a lease: another replica's look sees it held; a backup asked meanwhile waits for
        # nothing and is refused (bak.busy), as on one process.
        with Install() as inst:
            self.assertTrue(admin.backups._restoring.acquire(blocking=False))
            try:
                self.assertEqual(admin_db.rows(inst.db, "SELECT name FROM Lease"), [("restore",)])
                with admin.core.db() as con:
                    self.assertFalse(shared.take_lease(con, "restore", 60, holder="another replica"))
                with self.assertRaises(admin.core.Refused) as e:
                    admin.backups.create()
                self.assertEqual(e.exception.code, "busy")
            finally:
                admin.backups._restoring.release()
            self.assertEqual(admin_db.rows(inst.db, "SELECT name FROM Lease"), [])
            self.assertFalse(admin.backups._restoring.locked())

    def test_the_songs_change_holds_its_lease_while_it_runs(self):
        # SVC-042: a change of the songs on one replica keeps another's out (the lock file holds on one machine only).
        with Install():
            seen = []

            @admin.songs._serialized
            def change():
                with admin.core.db() as con:
                    seen.append(shared.lease_holder(con, "songs"))

            change()
            self.assertEqual(seen[0][0], shared.HOLDER)
            with admin.core.db() as con:
                self.assertIsNone(shared.lease_holder(con, "songs"))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class SharedValuesTest(unittest.TestCase):
    """SVC-043: values shown once, the server's secrets, the throttle's tries: in the database, the same for every
    replica."""

    def test_a_value_shown_once_is_taken_once(self):
        with Install():
            with admin.core.db() as con:
                token = shared.keep_once(con, "shown", {"name": "sena", "password": "pw"})
                self.assertNotIn(token, str(con.rows("SELECT token_hash FROM ShownOnce")))
                # Another kind, or no token: nothing.
                self.assertIsNone(shared.take_once(con, "other", token))
                self.assertEqual(shared.take_once(con, "shown", token)["name"], "sena")
                self.assertIsNone(shared.take_once(con, "shown", token))
                # One whose ten minutes are over: nothing.
                late = shared.keep_once(con, "shown", {"x": 1}, life=-1)
                self.assertIsNone(shared.take_once(con, "shown", late))

    def test_a_secret_made_once_whoever_asks_first(self):
        with Install():
            with admin.core.db() as con:
                first = shared.secret(con, "internal", lambda: "one")
                self.assertEqual(shared.secret(con, "internal", lambda: "two"), first)
                self.assertEqual(first, "one")

    def test_the_admin_door_counts_its_tries_in_the_database(self):
        # Two replicas count the same tries: the sixth wrong password from one address is refused whichever one answers.
        with Install() as inst:
            for _ in range(admin.auth.PER_IP):
                inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "wrong"})
            self.assertEqual(admin_db.rows(inst.db, "SELECT COUNT(*) FROM SignInTry WHERE door = 'admin'"), [(admin.auth.PER_IP,)])
            # Nothing of it in this process's memory: the database holds it.
            self.assertEqual(admin.auth._failures, {})
            other = admin.app.test_client()
            r = other.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"})
            self.assertIn(admin.strings.STRINGS["en"]["login.throttled"], r.get_data(as_text=True))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class GuardsTest(unittest.TestCase):
    """SVC-048: the writes the site makes too take the site's guards (the data layer's write locks, one per guard on MySQL,
    MariaDB and PostgreSQL): a refused sign-in at the admin pages' door under sign-in-try:admin, an account's link of a
    player under that player's guard (the site's claim of a player takes it), the old player's and the new one's in one
    order."""

    def guards_of(self, action):
        """Every guard a write took while action ran, in order."""
        seen, real = [], dbm.Database.attempts

        def spy(con, guard, tries=dbm.TRIES):
            seen.append(guard)
            return real(con, guard, tries)

        with mock.patch.object(dbm.Database, "attempts", spy):
            action()
        return seen

    def test_a_refused_sign_in_takes_its_doors_guard(self):
        with Install() as inst:
            guards = self.guards_of(lambda: inst.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "wrong"}))
            self.assertIn("sign-in-try:admin", guards)

    def test_a_link_takes_the_players_guards_in_one_order(self):
        with Install() as inst:
            admin_db.run(inst.db, "INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (9, 'Nine', '9', '9', 'n')")
            admin_db.run(inst.db, "INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (10, 'Ten', '10', '10', 't')")
            admin_db.run(inst.db, "INSERT INTO SiteUser (name, pass, created_at) VALUES ('sena', 'x', 1)")
            with admin.app.test_request_context():
                self.assertEqual(self.guards_of(lambda: admin.accounts.link("sena", "10"))[:1], ["player:10"])
                # From 10 to 9: both players' guards, the smaller name first (as any two links take them).
                self.assertEqual(self.guards_of(lambda: admin.accounts.link("sena", "9"))[:2], ["player:10", "player:9"])
                # Unlinked: the player it was linked to.
                self.assertEqual(self.guards_of(lambda: admin.accounts.link("sena", ""))[:1], ["player:9"])
            self.assertEqual(admin_db.rows(inst.db, "SELECT guid FROM SiteUser"), [(None,)])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class JobsAcrossCopiesTest(unittest.TestCase):
    """SVC-050: a job is the server's database's (Job, its lease job:<id> held while it runs): any copy of the admin
    service answers for it, and one whose copy stopped is said to have stopped with it, in the page's words."""

    def test_another_copys_job_is_answered_here_and_its_end_with_it(self):
        with Install() as inst:
            inst.sign_in()
            now = int(time.time())
            admin_db.run(inst.db, "INSERT INTO Job (id, kind, state, started, holder, details, log, said) "
                                  "VALUES ('other1', 'backup', 'running', ?, 'another copy', '{}', '[\"half way\"]', '')", (now,))
            admin_db.run(inst.db, "INSERT INTO Lease (name, holder, until, note) VALUES ('job:other1', 'another copy', ?, '')",
                         (now + 60,))
            answer = inst.client.get("/opendmtq/admin/jobs/other1").get_json()
            self.assertEqual((answer["state"], answer["log"], answer["why"]), ("running", ["half way"], None))
            # Its copy stopped: its lease ran out. Said once, and kept so in its row.
            admin_db.run(inst.db, "UPDATE Lease SET until = ? WHERE name = 'job:other1'", (now - 1,))
            answer = inst.client.get("/opendmtq/admin/jobs/other1").get_json()
            self.assertEqual((answer["state"], answer["why"]), ("failed", admin.strings.STRINGS["en"]["job.stopped_replica"]))
            self.assertEqual(admin_db.rows(inst.db, "SELECT state FROM Job WHERE id = 'other1'"), [("failed",)])
            inst.client.get("/opendmtq/admin/lang?to=ko")
            self.assertEqual(inst.client.get("/opendmtq/admin/jobs/other1").get_json()["why"],
                             admin.strings.STRINGS["ko"]["job.stopped_replica"])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class WorkerTest(unittest.TestCase):
    """SVC-044 to SVC-046: the worker's loop, its lease, its clean-up and its readiness."""

    def run_rounds(self, turn, rounds):
        """The worker's loop with the webhooks' turn given, every round at once, until it has run rounds turns."""
        stop = threading.Event()
        turns = []

        def counted():
            turns.append(1)
            if len(turns) >= rounds:
                stop.set()
            turn(len(turns))

        with mock.patch.object(admin.webhooks, "run_once", counted), mock.patch.object(worker, "WEBHOOKS_EVERY", 0), \
                mock.patch.object(worker, "RENEW", 0), mock.patch.object(worker, "figures", lambda: None), \
                mock.patch.object(admin.app.logger, "warning") as warned:
            worker.run(stop)
        return turns, warned

    def test_a_failing_turn_is_tried_again_and_a_lasting_failure_said_once(self):
        with Install():
            def turn(n):
                raise sqlite3.OperationalError("database is locked")
            turns, warned = self.run_rounds(turn, 5)
            self.assertEqual(len(turns), 5)
            self.assertEqual(sum("database is locked" in str(c) for c in warned.call_args_list), 1)

    def test_it_works_only_while_it_holds_the_lease(self):
        with Install():
            with admin.core.db() as con:
                shared.take_lease(con, worker.LEASE, 30, holder="another worker")
            stop = threading.Event()
            ran = []
            with mock.patch.object(admin.webhooks, "run_once", lambda: ran.append(1)), \
                    mock.patch.object(worker, "WEBHOOKS_EVERY", 0), mock.patch.object(worker, "RENEW", 0.05):
                threading.Timer(0.5, stop.set).start()
                worker.run(stop)
            # Another worker held it the whole time: nothing done here.
            self.assertEqual(ran, [])
            self.assertFalse(worker.state["holder"])

    def test_the_lease_names_the_address_served(self):
        # DB-181: a start at this server's new address tells its own worker from another server's by it.
        with Install(), mock.patch.dict(os.environ, {"PUBLIC_HOST": "192.168.1.10:8791"}):
            self.assertTrue(worker.hold())
            with admin.core.db() as con:
                self.assertEqual(shared.lease_holder(con, worker.LEASE)[2], "192.168.1.10:8791")
            worker.give_up()

    def test_it_gives_the_lease_back_when_it_stops(self):
        with Install() as inst:
            self.run_rounds(lambda n: None, 2)
            self.assertEqual(admin_db.rows(inst.db, "SELECT name FROM Lease WHERE name = 'worker'"), [])

    def test_the_admin_services_stop_gives_the_lease_back(self):
        # The admin service with the worker inside, stopped as each install kind stops it: SIGTERM to a process that does
        # not listen for it (waitress, as the host program and the Windows bundle run it), and to gunicorn (Docker
        # Compose, the chart). Its lease is given back at the stop (ADM-532; before, it stayed until it ran out, 30 s
        # after the stop, and a move to that database or a new server's check said "another OpenDMTQ server is using it
        # now" meanwhile).
        tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        waiting = "\n".join(["import time", "from opendmtq_tools import admin", "while True:", "    time.sleep(1)"])
        gunicorn = ["gunicorn", "-w", "1", "--threads", "2", "-b", "127.0.0.1:0", "opendmtq_tools.admin:app"]
        kinds = [("a process that does not listen for SIGTERM", [sys.executable, "-c", waiting])]
        if shutil.which("gunicorn"):
            kinds.append(("gunicorn", gunicorn))
        for kind, command in kinds:
            with self.subTest(kind=kind), Install() as inst:
                env = {k: v for k, v in os.environ.items() if not k.startswith(("LOG_", "DATABASE_", "CACHE_", "WORKER"))}
                env.update(OPENDMTQ_DB=inst.db, OPENDMTQ_STATE=inst.path("state"), OPENDMTQ_APK=inst.path("apk"),
                           OPENDMTQ_BACKUPS=inst.path("backups"), PUBLIC_HOST="192.168.1.10:8791", ADMIN_PASSWORD="pw",
                           OPENDMTQ_WEBHOOK_LOOP="on", PYTHONDONTWRITEBYTECODE="1")
                p = subprocess.Popen(command, cwd=tools, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                try:
                    held = []
                    for _ in range(600):
                        held = admin_db.rows(inst.db, "SELECT holder FROM Lease WHERE name = 'worker'")
                        if held or p.poll() is not None:
                            break
                        time.sleep(0.1)
                    self.assertTrue(held, f"{kind}: the worker took no lease ({p.poll()})")
                    p.terminate()
                    p.wait(60)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait(10)
                    p.stderr.close()
                self.assertEqual(admin_db.rows(inst.db, "SELECT holder FROM Lease WHERE name = 'worker'"), [], kind)

    def test_a_worker_of_its_own_leaves_the_owners_sign_in_alone(self):
        # SVC-090: the worker's pod beside a database server is not given the owner's password. Its start loads the admin
        # pages' modules, whose start's work writes the owner's sign-in for the players' site from that password: without
        # one it leaves the row as the admin pages wrote it (before: it deleted it, so the owner could not sign in to the
        # site, and a player could take the owner's ID).
        tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        kept = '{"name":"admin","pass":"pbkdf2_sha256$120000$00$11"}'
        for what, given, stays in (("not given", {}, True), ("given empty: none is set any more", {"ADMIN_PASSWORD": ""}, False)):
            with self.subTest(password=what), Install() as inst:
                admin_db.run(inst.db, "INSERT INTO ServerKey (name, secret, made_at) VALUES ('owner', ?, 1)", (kept,))
                env = {k: v for k, v in os.environ.items()
                       if not k.startswith(("LOG_", "DATABASE_", "CACHE_", "WORKER", "ADMIN_", "OPENDMTQ_ENV"))}
                env.update(OPENDMTQ_DB=inst.db, OPENDMTQ_STATE=inst.path("state"), OPENDMTQ_APK=inst.path("apk"),
                           OPENDMTQ_BACKUPS=inst.path("backups"), PUBLIC_HOST="192.168.1.10:8791", PYTHONDONTWRITEBYTECODE="1", **given)
                script = "\n".join([
                    "import time",
                    "from opendmtq_tools import worker",
                    "core, _, _ = worker.admin()",
                    "core._prepared.wait(120)",
                    # The start's work runs right after, in the prepare's own thread: the row's is the first of it.
                    "for _ in range(600):",
                    "    if not core._start_work:",
                    "        break",
                    "    time.sleep(0.1)",
                    "print('left', len(core._start_work))",
                ])
                done = subprocess.run([sys.executable, "-c", script], cwd=tools, env=env, capture_output=True, text=True, timeout=180)
                self.assertIn("left 0", done.stdout, done.stderr[-500:])
                self.assertEqual(admin_db.rows(inst.db, "SELECT secret FROM ServerKey WHERE name = 'owner'"), [(kept,)] if stays else [])

    def test_the_clean_up_without_the_runner_clears_what_ran_out(self):
        with Install() as inst:
            old = int(time.time()) - 7200
            admin_db.run(inst.db, "INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES ('a', 'admin', ?, ?)", (old, old))
            admin_db.run(inst.db, "INSERT INTO OneTimeLink (hash, account, next, expires) VALUES ('b', 'sena', '', ?)", (old,))
            admin_db.run(inst.db, "INSERT INTO ShownOnce (token_hash, kind, value, expires) VALUES ('c', 'shown', '{}', ?)", (old,))
            admin_db.run(inst.db, "INSERT INTO SignInTry (door, address, at) VALUES ('admin', '192.0.2.1', ?)", (old,))
            # DB-191: a sign-in that left for a provider and never came back; the record of those that did, a month of it and
            # each provider's newest 1,000.
            for state, until in (("gone", old), ("under way", old + 86400)):
                admin_db.run(inst.db, "INSERT INTO SignInFlow (state_hash, provider, door, nonce, verifier, return_url, carry, expires) "
                                      "VALUES (?, 'p', 'site', 'n', 'v', 'https://dmtq.example.com/opendmtq/sso/callback', '{}', ?)",
                             (state, until))
            for provider, at, n in (("p", old - 31 * 86400, 2), ("p", old, 1003), ("q", old, 4)):
                con = sqlite3.connect(inst.db)
                con.executemany("INSERT INTO SignInEvent (at, provider, door, outcome) VALUES (?, ?, 'site', 'ok')", [(at, provider)] * n)
                con.commit()
                con.close()
            with mock.patch.object(admin.core, "setup_db", lambda *a, **k: (None, "no PHP")):
                worker.cleanup()
            for table in ("AdminSession", "OneTimeLink", "ShownOnce", "SignInTry"):
                self.assertEqual(admin_db.rows(inst.db, f"SELECT COUNT(*) FROM {table}"), [(0,)], table)
            self.assertEqual(admin_db.rows(inst.db, "SELECT state_hash FROM SignInFlow"), [("under way",)])
            self.assertEqual(admin_db.rows(inst.db, "SELECT provider, COUNT(*), MIN(at) FROM SignInEvent GROUP BY provider ORDER BY provider"),
                             [("p", 1000, old), ("q", 4, old)])

    def test_the_daily_clean_up_is_the_runners_maintenance(self):
        # With PHP's command line: setup-db.php --maintenance on the server's database.
        if not admin_db.php():
            self.skipTest("needs PHP's command line")
        with Install() as inst, mock.patch.dict(os.environ, {"OPENDMTQ_PHP": admin_db.php(), "OPENDMTQ_SETUP_DB": admin_db.SETUP_DB}):
            old = int(time.time()) - 2 * 365 * 86400
            admin_db.run(inst.db, "INSERT INTO PlayLog (user_id, pattern_id, score, played_at) VALUES (7, 1, 100, ?)", (old,))
            worker.cleanup()
            self.assertEqual(admin_db.rows(inst.db, "SELECT COUNT(*) FROM PlayLog"), [(0,)])

    def test_its_readiness_says_the_holder(self):
        with Install():
            ok, answer = worker.ready()
            self.assertTrue(ok, answer)
            self.assertIn("lease", answer)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class ProbesTest(unittest.TestCase):
    """SVC-047: the admin service's health and readiness, with no sign-in."""

    def test_health_and_ready(self):
        with Install() as inst:
            admin.core._prepared.set()
            self.assertEqual(inst.client.get("/opendmtq/admin/health").get_json(), {"ok": True, "role": "admin"})
            r = inst.client.get("/opendmtq/admin/ready")
            # As the server's parts answer theirs (portal/ready.php): the role, the database's kind and version, the cache.
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json(), {"ready": True, "role": "admin", "database": "sqlite", "schema": admin_db.schema().version,
                                            "cache": "none"})

    def test_a_database_behind_the_code_is_not_ready(self):
        with Install() as inst:
            admin.core._prepared.set()
            admin_db.run(inst.db, "DELETE FROM OdqSchema")
            r = inst.client.get("/opendmtq/admin/ready")
            self.assertEqual((r.status_code, r.get_json()["why"]), (503, "schema_behind"))

    def test_no_database_is_not_ready(self):
        with Install(database=False) as inst:
            admin.core._prepared.set()
            r = inst.client.get("/opendmtq/admin/ready")
            self.assertEqual((r.status_code, r.get_json()["why"]), (503, "database"))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class LogsFromTheStartTest(unittest.TestCase):
    """MON-058, MON-059: the admin service's own lines and a worker's follow LOG_FORMAT and LOG_LEVEL from their start,
    nothing asked through the pages: JSON lines with their part for a log collector, at the level asked for."""

    def test_the_admin_service_from_its_start(self):
        # MON-058: a start of the admin service as the image makes it (its own process, the settings from the
        # environment), the database prepared, the start's work done: its first line of its own is already JSON.
        with Install() as inst:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("LOG_", "DATABASE_", "CACHE_", "METRICS"))}
            env.update(OPENDMTQ_DB=inst.db, OPENDMTQ_STATE=inst.path("state"), OPENDMTQ_APK=inst.path("apk"),
                       OPENDMTQ_BACKUPS=inst.path("backups"), PUBLIC_HOST="192.168.1.10:8791", ADMIN_PASSWORD="pw",
                       LOG_FORMAT="json", LOG_LEVEL="info", OPENDMTQ_WEBHOOK_LOOP="off", PYTHONDONTWRITEBYTECODE="1")
            script = "\n".join([
                "import logging, time",
                "from opendmtq_tools import admin, worker",
                "admin.core._prepared.wait(120)",
                # The start's work runs right after the database is prepared, in the prepare's own thread.
                "for _ in range(600):",
                "    if getattr(worker, 'follow_logging', None) not in admin.core._start_work:",
                "        break",
                "    time.sleep(0.1)",
                "logging.getLogger('opendmtq').warning('the admin service started')",
            ])
            tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            done = subprocess.run([sys.executable, "-c", script], cwd=tools, env=env, capture_output=True, text=True,
                                  timeout=180)
            said = [line for line in (done.stdout + done.stderr).splitlines() if "the admin service started" in line]
            self.assertTrue(said, done.stdout[-500:] + done.stderr[-500:])
            line = json.loads(said[-1])
            self.assertEqual((line["level"], line["part"], line["message"]), ("warning", "admin", "the admin service started"))

    def test_a_worker_of_its_own_says_its_part(self):
        # MON-059: a worker of its own (WORKER=apart) at its start: its lines as JSON with the worker's part.
        import logging
        from opendmtq_tools import metrics
        from opendmtq_tools.admin import settings
        handler = logging.StreamHandler()
        logger = logging.getLogger("opendmtq")
        logger.addHandler(handler)
        try:
            with Install(), mock.patch.dict(os.environ, {"LOG_FORMAT": "json", "LOG_LEVEL": "warning"}), \
                    mock.patch.object(metrics, "PART", "worker"):
                self.assertTrue(worker.follow_logging())
                record = logging.LogRecord("opendmtq.worker", logging.WARNING, __file__, 1, "a %s line", ("worker's",), None)
                line = json.loads(handler.formatter.format(record))
                self.assertEqual((line["level"], line["part"], line["message"]), ("warning", "worker", "a worker's line"))
                self.assertEqual(logger.level, logging.WARNING)
                # A second look keeps one part, not a formatter in a formatter.
                worker.follow_logging()
                self.assertIsInstance(handler.formatter.inner, settings.JsonLines)
        finally:
            logger.removeHandler(handler)
            settings.apply_logging("text", "info")


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class NetworkLeaseTest(unittest.TestCase):
    """SVC-049: the leases and the values shown once on the run's network database (OPENDMTQ_TEST_DATABASE_URL, as
    tests/data/run.sh and CI's db job set it): one holder of eight takers at once, renewed, run out, given back by its
    holder alone; of two takers of a value shown once, one gets it. Skipped without a network database."""

    @classmethod
    def setUpClass(cls):
        cls.settings = backend_settings()
        if cls.settings is None:
            raise unittest.SkipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        cls.schema = schema_or_skip()

    def handle(self):
        """A connection of the test's own to the network database, closed with the test."""
        con = dbm.connect(self.settings, "test", timed=False, schema=self.schema)
        self.addCleanup(con.close)
        return con

    def setUp(self):
        con = self.handle()
        # The tables as the migrations leave them, made once a run (MySQL takes seconds), emptied for each test.
        if self.settings.url not in MADE:
            make_schema(con, self.schema)
            MADE.add(self.settings.url)
        else:
            empty_tables(con, self.schema)

    def test_one_holder_at_a_time_and_its_time_runs_out(self):
        con = self.handle()
        self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))
        self.assertFalse(shared.take_lease(con, "worker", 30, holder="b"))
        # Renewed by its holder, also within the same second (the count of rows it matched, not of rows it changed).
        self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))
        self.assertTrue(shared.take_lease(con, "worker", 30, holder="a"))
        self.assertEqual(shared.lease_holder(con, "worker")[0], "a")
        con.execute("UPDATE Lease SET until = ? WHERE name = 'worker'", (int(time.time()) - 1,))
        self.assertIsNone(shared.lease_holder(con, "worker"))
        self.assertTrue(shared.take_lease(con, "worker", 30, holder="b"))
        self.assertFalse(shared.give_back(con, "worker", holder="a"))
        self.assertTrue(shared.give_back(con, "worker", holder="b"))

    def test_eight_takers_at_once_one_gets_it(self):
        won, start = [], threading.Barrier(8)
        handles = [self.handle() for _ in range(8)]

        def take(i):
            start.wait()
            if shared.take_lease(handles[i], "build", 30, holder=f"h{i}"):
                won.append(i)

        threads = [threading.Thread(target=take, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(won), 1, won)

    def test_a_value_shown_once_goes_to_one_of_two_takers(self):
        con = self.handle()
        token = shared.keep_once(con, "shown", {"name": "sena"})
        got, start = [], threading.Barrier(2)
        handles = [self.handle(), self.handle()]

        def take(i):
            start.wait()
            found = shared.take_once(handles[i], "shown", token)
            if found is not None:
                got.append(found["name"])

        threads = [threading.Thread(target=take, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, ["sena"])

    def test_a_refused_sign_in_counts_under_its_doors_guard(self):
        con = self.handle()
        for _ in range(3):
            shared.note_try(con, "admin", "192.0.2.7")
        self.assertEqual(shared.tries(con, "admin", "192.0.2.7"), 3)
        self.assertEqual(shared.tries(con, "site", "192.0.2.7"), 0)


if __name__ == "__main__":
    unittest.main()
