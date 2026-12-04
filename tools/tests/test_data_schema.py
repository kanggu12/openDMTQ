"""The schema read and rendered by the Python layer (opendmtq_tools/data/schema.py): on SQLite the database the server's
own start makes today (setup-db.php, run here when PHP's command line is at hand: the tools image has it), table by
table, index by index, trigger by trigger; on the run's network database every table, its first rows and PostgreSQL's
functions; the columns a copy and a dump carry; where the schema's folder is found."""

import contextlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import schema as sm

from .test_data_common import backend_or_skip, make_schema, schema_or_skip, sqlite_settings

# The server's start, which makes today's SQLite database.
SETUP_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "server", "game",
                        "bin", "setup-db.php")

# The columns of setup-db.php's tables that the admin pages add, not the server's start (until the migrations make every
# column: then setup-db.php makes them too and this list has nothing left to excuse).
ADMIN_COLUMNS = {("SiteUser", "guid")}


def structure(con):
    """A SQLite database's tables as SQLite itself describes them: each table's columns (name, declared type, NOT NULL,
    default, place in the key), its indexes (columns, unique, the WHERE of a partial one), and the triggers' text."""
    out = {}
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
        cols = [tuple(r[1:]) for r in con.execute(f"PRAGMA table_info({name})")]
        indexes = {}
        for row in con.execute(f"PRAGMA index_list({name})"):
            index, unique, origin, partial = row[1], row[2], row[3], row[4]
            columns = [r[2] for r in con.execute(f"PRAGMA index_info({index})")]
            sql_text = con.execute("SELECT sql FROM sqlite_master WHERE name = ?", (index,)).fetchone()[0]
            where = sql_text.split(" WHERE ", 1)[1] if sql_text and " WHERE " in sql_text else None
            # SQLite's own names for a key's index (sqlite_autoindex_T_1) are its, whatever made them.
            key = index if not index.startswith("sqlite_autoindex_") else f"auto {origin} {columns}"
            indexes[key] = (columns, unique, where)
        out[name] = (cols, indexes)
    triggers = {n: " ".join(s.split()) for n, s in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")}
    return out, triggers


class SqliteAsToday(unittest.TestCase):
    """DB-078: the layer's SQLite rendering makes the tables setup-db.php makes today, as SQLite describes them."""

    def test_same_as_setup_db(self):
        schema = schema_or_skip()
        if not shutil.which("php") or not os.path.isfile(SETUP_DB):
            self.skipTest("needs PHP's command line and server/game/bin/setup-db.php (the tools image has both)")
        with tempfile.TemporaryDirectory() as d:
            theirs = os.path.join(d, "start", "dmtq.db3")
            os.makedirs(os.path.dirname(theirs))
            run = subprocess.run(["php", SETUP_DB, theirs], capture_output=True, text=True, cwd=d, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            ours = dbm.Database.connect(sqlite_settings(d, "ours.db3"), "test", schema=schema, create=True)
            for statement in schema.create("sqlite"):
                ours.raw.execute(statement)
            ours.close()
            # Closed at the block's end (sqlite3's own with only commits): Windows deletes no folder with a file open.
            with contextlib.closing(sqlite3.connect(theirs)) as a, \
                    contextlib.closing(sqlite3.connect(os.path.join(d, "ours.db3"))) as b:
                (tables_a, triggers_a), (tables_b, triggers_b) = structure(a), structure(b)
            self.assertGreater(len(tables_a), 10)
            for name, shape in tables_a.items():
                self.assertIn(name, tables_b, f"setup-db.php makes {name}; the schema does not")
                # A column a later schema version adds (since >= 1) that this setup-db.php does not make yet is the
                # migrations' (server/game/src/data/migrate.php): every other column exactly as the start makes it.
                have = {c[0] for c in shape[0]}
                later = {c.name for c in schema.table(name).columns if c.since and c.name not in have}
                # And the columns the admin pages add today, not the start (admin/auth.py ACCOUNT_GUID).
                later |= {c for t, c in ADMIN_COLUMNS if t == name and c not in have}
                self.assertEqual([c for c in tables_b[name][0] if c[0] not in later], shape[0], f"{name}'s columns")
                self.assertEqual(tables_b[name][1], shape[1], f"{name}'s indexes")
            self.assertEqual({k: v for k, v in triggers_b.items() if k in triggers_a}, triggers_a)
            self.assertEqual(set(triggers_a) - set(triggers_b), set())
            # BoardStamp's one row, as the start makes it.
            with contextlib.closing(sqlite3.connect(os.path.join(d, "ours.db3"))) as b:
                self.assertEqual(b.execute("SELECT COUNT(*), SUM(n) FROM BoardStamp").fetchone(), (1, 0))


class FullDisk(unittest.TestCase):
    """DB-215: an older release's file whose disk has no room left for the tables' change: the start says that the disk is full (SQLite itself
    says "disk I/O error"), the file is as it was, and with room again the same start brings it up to date."""

    # A container's own small disk, which no other program is in.
    DISK = "/dev/shm"

    def test_a_start_with_no_room_for_the_tables_change(self):
        if not shutil.which("php") or not os.path.isfile(SETUP_DB):
            self.skipTest("needs PHP's command line and server/game/bin/setup-db.php (the tools image has both)")
        if not os.path.ismount(self.DISK) or shutil.disk_usage(self.DISK).total > 256 * 1024 ** 2 or not os.access(self.DISK, os.W_OK):
            self.skipTest("needs a small disk of its own (a container's /dev/shm)")
        with tempfile.TemporaryDirectory(dir=self.DISK) as d:
            path, filler = os.path.join(d, "dmtq.db3"), os.path.join(d, "filler")
            start = lambda: subprocess.run(["php", SETUP_DB, path], capture_output=True, text=True, cwd=d, timeout=120)
            self.assertEqual(start().returncode, 0)
            # As 0.7.0 had it: no column for the mark of a save by the keys, and plays enough that its change takes pages.
            with contextlib.closing(sqlite3.connect(path)) as con:
                con.execute("DROP INDEX IF EXISTS Play_keys")
                con.execute("ALTER TABLE Play DROP COLUMN keys")
                con.execute("DROP TABLE OdqSchema")
                con.executemany("INSERT INTO Play (pattern_id, user_id, score) VALUES (?, 2, 5)", [(n,) for n in range(4000)])
                con.commit()
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            rows = lambda: self.rows(path)
            before = rows()
            with open(filler, "wb") as f:
                f.write(b"\0" * max(0, shutil.disk_usage(d).free - 40 * 1024))
            full = start()
            self.assertEqual(full.returncode, 1, full.stderr)
            # (PHP's own warnings are before it, in the log alone.)
            self.assertEqual(full.stderr.splitlines()[-1], "opendmtq: cannot add the column keys to the table Play: the disk is full")
            os.remove(filler)
            self.assertEqual(rows(), before)
            again = start()
            self.assertEqual((again.returncode, again.stderr), (0, ""))
            self.assertEqual(rows(), before)

    def rows(self, path):
        with contextlib.closing(sqlite3.connect(path)) as con:
            return con.execute("SELECT COUNT(*), SUM(score) FROM Play").fetchone(), con.execute("PRAGMA quick_check(1)").fetchone()

    def test_what_is_no_full_disk_keeps_its_words(self):
        source = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(SETUP_DB))), "game", "src", "data", "sqlite_upgrade.php")
        if not shutil.which("php") or not os.path.isfile(source):
            self.skipTest("needs PHP's command line and server/game (the tools image has both)")
        with tempfile.TemporaryDirectory() as d:
            says = lambda words: subprocess.run(["php", "-r", "require $argv[1]; echo odq_sqlite_says($argv[2], $argv[3]);", source, words,
                                                 os.path.join(d, "dmtq.db3")], capture_output=True, text=True, timeout=60).stdout
            self.assertEqual([says(w) for w in ("database or disk is full", "file is not a database", "disk I/O error")],
                             ["the disk is full", "file is not a database", "disk I/O error"])


class NetworkSchema(unittest.TestCase):
    """DB-079: the schema made from nothing on the run's network database: every table, its first rows, PostgreSQL's
    functions as the rewriter names them, a case-free name case-free."""

    def test_made_from_nothing(self):
        schema = schema_or_skip()
        s = backend_or_skip()
        d = dbm.Database.connect(s, "test", timed=False, schema=schema)
        self.addCleanup(d.close)
        make_schema(d, schema)
        for table in schema.tables_on(d.dialect):
            d.value(f"SELECT COUNT(*) FROM {d.q(table.name)}")
        self.assertEqual(d.value("SELECT COUNT(*) FROM BoardStamp"), schema.table("BoardStamp").slots or 16)
        if d.dialect in ("mysql", "mariadb"):
            self.assertEqual(d.value("SELECT name FROM OdqLock"), "global")
        if d.dialect == "pgsql":
            self.assertEqual([tuple(r) for r in d.rows("SELECT odq_int('12ab'), odq_int('x'), odq_int('  -7'), odq_int(NULL), "
                                                       "odq_int(3.9), odq_greatest(1, NULL), odq_least(2, 5)")],
                             [(12, 0, -7, None, 3, None, 2)])
        d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Ann', 'x', 0, 1)")
        self.assertEqual(d.value("SELECT COUNT(*) FROM SiteUser WHERE name = 'ANN'"), 1)


class Columns(unittest.TestCase):
    """DB-080: the columns a copy and a dump carry, and the order they are read in."""

    def test_columns(self):
        schema = schema_or_skip()
        member = schema.table("Member")
        self.assertEqual(member.data_columns("sqlite")[0], "rowid")
        self.assertEqual(member.order("sqlite"), ["rowid"])
        self.assertTrue(member.has_rowid_column("mysql"))
        self.assertFalse(member.has_rowid_column("sqlite"))
        self.assertEqual(schema.table("PlayLog").order("pgsql"), ["id"])
        hook = schema.table("Webhook")
        self.assertNotIn("url_hash", hook.data_columns("mysql"))
        self.assertIn("url_hash", [c.name for c in hook.columns_on("mysql")])
        self.assertNotIn("url_hash", [c.name for c in hook.columns_on("pgsql")])
        stamp = schema.table("BoardStamp")
        self.assertEqual([c.name for c in stamp.columns_on("sqlite")], ["n"])
        self.assertEqual(stamp.order("pgsql"), ["slot"])
        self.assertTrue(sm.PROCESS_TABLES <= {t.name for t in schema.tables})
        self.assertFalse(schema.table("ServerKey").backup)
        self.assertEqual(schema.replace_shape("WebhookState"), (["name"], ["name", "value"]))
        self.assertIsNone(schema.replace_shape("NoSuchTable"))


class Folder(unittest.TestCase):
    """DB-081: the schema's folder: $OPENDMTQ_APP/schema where it holds schema.json, else the tree's server/schema."""

    def test_folder(self):
        old = os.environ.get("OPENDMTQ_APP")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["OPENDMTQ_APP"] = d
                tree = sm.schema_folder()
                self.assertTrue(tree.endswith(os.path.join("server", "schema")))
                os.makedirs(os.path.join(d, "schema"))
                open(os.path.join(d, "schema", "schema.json"), "w").close()
                self.assertEqual(sm.schema_folder(), os.path.join(d, "schema"))
        finally:
            if old is None:
                os.environ.pop("OPENDMTQ_APP", None)
            else:
                os.environ["OPENDMTQ_APP"] = old


if __name__ == "__main__":
    unittest.main()
