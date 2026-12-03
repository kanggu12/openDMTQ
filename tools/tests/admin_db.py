"""The admin pages' tests' databases, as the server's start leaves them since 0.12.0 (the admin pages make no table of
their own any more): a new one from the schema (server/schema/schema.json in its SQLite rendering at its version, which
is setup-db.php's own database from nothing: test_data_schema checks the two alike), and one of an older release brought
up to date by the server's own runner (setup-db.php --migrate-only, where PHP's command line is there: the tools image
has it). No test here."""

import json
import os
import shutil
import sqlite3
import subprocess
import unittest

from opendmtq_tools.data import schema as db_schema

# The repository's server/ beside tools/: the runner and the schema, as the tools image's tests mount them.
SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "server")
SETUP_DB = os.path.join(SERVER, "game", "bin", "setup-db.php")
# A picture of one pixel, as base64: what a request carries one as.
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGM4oaEBAALUARkFUI+kAAAAAElFTkSuQmCC"

_schema = []


def schema():
    """The schema, loaded once a run (None without its file: server/schema is the PHP layer's, mounted beside tools/)."""
    if not _schema:
        try:
            _schema.append(db_schema.Schema.load())
        except (OSError, ValueError):
            _schema.append(None)
    return _schema[0]


def make(path):
    """A new database at path as the server's start makes one: every table, index and trigger of the schema at its
    version, its first rows (the rankings' change number), and OdqSchema's row of that version."""
    found = schema()
    if found is None:
        raise unittest.SkipTest("no server/schema/schema.json beside tools/: the data layer's schema")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # One transaction for all of it: a test makes one for every server, and a commit a statement is a disk's wait each.
    con = sqlite3.connect(path, isolation_level=None)
    try:
        con.execute("BEGIN")
        for statement in found.create("sqlite"):
            con.execute(statement)
        con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, ?, ?, ?)",
                    (found.version, "test", 1, "test"))
        con.execute("COMMIT")
    finally:
        con.close()
    return path


def rows(path, sql, params=()):
    """Every row of a statement on the SQLite database at path, as tuples (a test's own look, apart from the pages)."""
    con = sqlite3.connect(path)
    try:
        return [tuple(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def run(path, sql, params=()):
    """A statement of a test's own on the SQLite database at path, committed."""
    con = sqlite3.connect(path)
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def state(path, name):
    """ServerState's value under name in the database at path, decoded from its JSON (None for none)."""
    found = rows(path, "SELECT value FROM ServerState WHERE name = ?", (name,))
    return json.loads(found[0][0]) if found else None


def put_state(path, name, raw):
    """ServerState's row name made the text raw as it is (a value another program, or an older one, wrote)."""
    run(path, "INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, 1) "
              "ON CONFLICT (name) DO UPDATE SET value = excluded.value", (name, raw))


def secret(path, name):
    """ServerKey's secret under name in the database at path (None for none)."""
    found = rows(path, "SELECT secret FROM ServerKey WHERE name = ?", (name,))
    return found[0][0] if found else None


def stream_note(path, guid, at, ended=None):
    """What the live view notes in the database of a player's stream (server/portal/live_lib.php live_stream_note()): a
    segment stored at `at` (stream_at, the stream going on), or the moment the phone ended it (ended). Their switch's row
    made where there is none, off (the live view takes uploads of a player switched on only)."""
    run(path, "INSERT OR IGNORE INTO LiveSwitch (guid, live) VALUES (?, 0)", (guid,))
    if ended is None:
        run(path, "UPDATE LiveSwitch SET stream_at = ?, stream_ended = NULL WHERE guid = ?", (int(at), guid))
    else:
        run(path, "UPDATE LiveSwitch SET stream_at = ?, stream_ended = ? WHERE guid = ?", (int(at), int(ended), guid))


def changes(path):
    """The record of changes in the database at path, oldest first, each line as the pages read it (its own fields and
    its extra's)."""
    out = []
    for at, what, target, named, who, extra in rows(path, "SELECT at, what, target, named, who, extra FROM AuditLog ORDER BY id"):
        line = json.loads(extra) if extra else {}
        line.update(at=at, what=what, target=target or "", named=bool(named), who=who or "")
        out.append(line)
    return out


def php():
    """PHP's command line, or None (the tests that need the runner skip without it)."""
    return os.environ.get("OPENDMTQ_PHP") or shutil.which("php")


def migrate(path):
    """An older release's database at path brought to this release's schema by the server's own runner, as the server's
    start does it: its output. Skips the test without PHP's command line."""
    program = php()
    if not program or not os.path.isfile(SETUP_DB):
        raise unittest.SkipTest("needs PHP's command line and server/game/bin/setup-db.php (the tools image has them)")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABASE_")}
    done = subprocess.run([program, SETUP_DB, path, "--migrate-only"], capture_output=True, text=True, env=env, timeout=120)
    if done.returncode != 0:
        raise AssertionError(f"setup-db.php failed ({done.returncode}): {done.stdout}{done.stderr}")
    return done.stdout
