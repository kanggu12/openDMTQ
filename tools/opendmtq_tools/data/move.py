"""Backups, restores and moves are one path: a backup's database is always a SQLite snapshot at the schema's
version, made here from any database; a restore loads a snapshot into whichever database the server uses, keeping what
the live server keeps (its tokens, sign-in providers, accounts, webhooks, sign-ins, broadcast switches and settings, its
own state); a move is a snapshot of every table, a load into the new database, and the two canonical dumps compared byte
for byte.

    snapshot(db, path)           a SQLite file of the backup's tables (every table but the process' own with whole=True)
    load(db, path)               a snapshot's rows into db, every other row of those tables gone (a move's copy)
    restore_into(db, path)       a backup restored into a network database in one transaction, today's rows kept
    read_kept(db), put_kept()    the restore's rules: what of the live server a restored database keeps
    dump(db, out), digests(db)   the canonical dump: every table in its key's order, each row as JSON of its schema types
    check_source(db, dialect)    the values a target would refuse (texts longer than a key takes, numbers that are none)
    check_target(settings)       whether a database can take this server's data (it answers, its version, its rights)
    copy(source, target)         a move's copy: snapshot, load, the dumps compared

The keep rules live here once: the admin pages' restore (admin/backups.py) and ./opendmtq restore
(cli/opendmtq_cli/keep_tokens.py) are calls of read_kept() and put_kept().
"""

import contextlib
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
import urllib.parse

from . import db as db_module
from . import schema as schema_module
from . import sqlite_file as sqlite_file_module
from .db import DbError

# Rows read or written in one go (batches of 5,000: no table is ever held whole), and rows in one INSERT on a network
# database.
READ_BATCH = 5000
INSERT_ROWS = 500
# And as much text in one INSERT, where the rows are long (the mails' pictures, half a megabyte each): MariaDB takes no statement of more than
# 16 MB as it comes (max_allowed_packet), and a text can be twice as long in it.
INSERT_TEXT = 2 * 1024 * 1024

# How far a restore moves the rankings' change number past the live database's (admin/backups.py STAMP_MARGIN): more
# saves than a server takes in the time a restore takes, so that no board kept before it is taken for the restored data.
STAMP_MARGIN = 1_000_000

# The game player the server's own check plays as (admin/core.py CHECK_UDID): nobody's player.
CHECK_UDID = "opendmtq-check"

# ServerState's row that a restore takes from the backup (the site's notice); every other row stays today's.
BACKUP_STATE = ("notice",)

# What the names of its rows for the API tokens that were ended begin with, the token's id after it (shared.py).
TOKEN_ENDED = "token_ended:"

# The dump's first line: what it is and which schema it is of (2: the server's secrets by their digests, SECRET_COLUMNS).
DUMP_FORMAT = 2

# What a dump for support gives of the server's secrets: each by its SHA-256 alone (hidden()), so that two dumps of the same
# data still hold the same bytes and none holds a secret. The tables a backup leaves out (the keys, the admin pages'
# sessions, the throttles, the one-time links and values shown once) as one line of their rows' count and digest; and
# these columns of the others, value by value: a site account's password hash, an API token's, a game sign-in's token,
# key and play token, a webhook's address (a chat's own token is in it), a sign-in provider's secrets (encrypted, and still
# no one else's). A move compares the whole rows (digests()).
SECRET_COLUMNS = {"ApiToken": ("hash",), "SiteUser": ("pass",), "SignIn": ("access", "key", "play_token"),
                  "Webhook": ("url",), "IdentityProvider": ("secrets",)}


class MoveError(Exception):
    """A move or a restore that stopped. why: differ (the dumps differ: table names the first), too_long, bad_value,
    newer, older (the database is not at the schema's version), not_sqlite; rows: the rows a check names."""

    def __init__(self, why, detail="", table="", rows=None):
        super().__init__(f"{why}: {detail}" if detail else why)
        self.why = why
        self.detail = detail
        self.table = table
        self.rows = rows or []


def schema_of(db):
    """The schema a handle renders with (loaded once)."""
    return db._schema()


def copied_tables(schema, whole):
    """The tables a snapshot or a load carries: a backup's (backup: true), or for a move every table but the process'
    own (the guards' rows, the leases, the jobs: the running server's, never its data)."""
    out = []
    for table in schema.tables:
        # The guards' rows, the leases and the jobs are never copied: the server that starts on the copy makes its own.
        if table.name in schema_module.PROCESS_TABLES:
            continue
        # A backup leaves out the secrets, sessions and throttles; a move copies them too (it is the same server).
        if whole or table.backup:
            out.append(table)
    return out


def select_sql(db, table, columns, after):
    """A batch's SELECT of table's columns in its key's order, after the last key read (keyset paging: every batch
    reads on from where the last stopped, in the database's own order of the key)."""
    q = db.q
    key = table.order("sqlite")
    names = ", ".join("rowid" if c == "rowid" and db.dialect == "sqlite" else q(c) for c in columns)
    keys = ["rowid" if k == "rowid" and db.dialect == "sqlite" else q(k) for k in key]
    mark = "?" if db.dialect == "sqlite" else "%s"
    where = ""
    if after is not None:
        if len(keys) == 1:
            where = f" WHERE {keys[0]} > {mark}"
        else:
            where = f" WHERE ({', '.join(keys)}) > ({', '.join(mark for _ in keys)})"
    return f"SELECT {names} FROM {q(table.name)}{where} ORDER BY {', '.join(keys)} LIMIT {READ_BATCH}"


def read_rows(db, table, columns=None):
    """table's rows from db in batches (lists of tuples in columns' order, SQLite's types), in its key's order on
    db."""
    columns = columns or table.data_columns(db.dialect if db.dialect != "sqlite" else "sqlite")
    key = table.order("sqlite")
    # Where the key's columns are in a row, to read the last key of a batch.
    places = [columns.index(k) for k in key]
    after = None
    while True:
        statement = select_sql(db, table, columns, after)
        # The first batch has no key to read on from.
        values = list(after) if after is not None else None
        if db.dialect == "sqlite":
            try:
                batch = [tuple(r) for r in db.raw.execute(statement, values or ())]
            except sqlite3.Error as e:
                raise db._error(e) from e
        else:
            raw = db._raw(statement, values)
            batch = [tuple(db_module.plain(v) for v in r) for r in raw.fetchall()]
        if not batch:
            return
        yield batch
        if len(batch) < READ_BATCH:
            return
        after = tuple(batch[-1][p] for p in places)


def board_stamp(db):
    """The rankings' change number in db: the sum of BoardStamp's rows (one on SQLite, sixteen elsewhere), 0 without
    one."""
    try:
        return int(db.value("SELECT SUM(n) FROM BoardStamp") or 0)
    except DbError:
        return 0


@contextlib.contextmanager
def consistent_read(db):
    """One read with one consistent view of a network database: every table as it stood at one moment,
    writers going on meanwhile. SQLite reads its own snapshot (the online backup)."""
    if db.dialect == "sqlite":
        yield
        return
    if db.dialect == "pgsql":
        db._raw("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    else:
        db._raw("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db._raw("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
    # Its reads are the transaction's (none of them breaks a write: there is none), from a clean state and back to one.
    db._broken = None
    db._depth = 1
    try:
        yield
    finally:
        db._depth = 0
        db._broken = None
        try:
            db.raw.commit()
        finally:
            if db.dialect != "pgsql":
                db._raw("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")


def sqlite_file(path):
    """A connection of the layer to a new SQLite file at path (a file there already is replaced)."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    from .settings import DbSettings
    return db_module.Database.connect(DbSettings("sqlite", path=path), "move", timed=False, create=True)


def insert_sqlite(target, table, columns, rows):
    """rows into a SQLite table, SQLite's own row number among the columns where the table keeps it."""
    names = ", ".join(columns)
    marks = ", ".join("?" for _ in columns)
    try:
        target.raw.executemany(f"INSERT INTO {table.name} ({names}) VALUES ({marks})", rows)
    except sqlite3.Error as e:
        raise target._error(e) from e


def snapshot(db, path, whole=False, progress=None, tables=None):
    """A SQLite file at path holding db's data at the schema's version: a backup's tables (whole: every table but the
    process' own, as a move copies them; tables: those of them alone, by name, as a move's copy again of the tables that
    changed takes them). From SQLite, the online backup, as today, without the rows of the tables a
    backup leaves out (the keys, the sessions, the throttles), their bytes overwritten with zeros (secure_delete) so that
    none stays in the file; from the network databases, one consistent read into a file made from the schema's SQLite
    rendering, the change
    number's sixteen rows as their sum. Ends with SQLite's own check of the file. Returns the rows copied by table."""
    schema = schema_of(db)
    names = tables
    tables = [t for t in copied_tables(schema, whole) if names is None or t.name in names]
    counts = {}
    if db.dialect == "sqlite":
        for suffix in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        out = sqlite3.connect(path)
        try:
            with out:
                db.raw.backup(out)
            names = {r[0] for r in out.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if not whole:
                # The tables a backup leaves out: their rows go, their bytes overwritten with zeros (secure_delete), so
                # that no key or session stays in the file's free pages.
                out.execute("PRAGMA secure_delete = ON")
                with out:
                    for table in schema.tables:
                        if not table.backup and table.name in names:
                            out.execute(f"DELETE FROM {table.name}")
            for table in tables:
                if table.name in names:
                    counts[table.name] = out.execute(f"SELECT COUNT(*) FROM {table.name}").fetchone()[0]
            if out.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise MoveError("damaged", path)
        finally:
            out.close()
        return counts
    version = db.schema_version()
    if version != schema.version:
        raise MoveError("older" if (version or 0) < schema.version else "newer", str(version))
    target = sqlite_file(path)
    try:
        # The tables and their first rows (BoardStamp's one), the indexes and triggers after the rows (faster, and the
        # triggers would count every copied row of the boards' tables).
        for statement in schema.create("sqlite", tables=[t.name for t in tables], indexes=False, triggers=False):
            target.raw.execute(statement)
        with consistent_read(db):
            for table in tables:
                if table.name == "BoardStamp":
                    # The sixteen rows as one: their sum is the number.
                    target.raw.execute("UPDATE BoardStamp SET n = ?", (board_stamp(db),))
                    counts[table.name] = 1
                    continue
                columns = table.data_columns("sqlite")
                n = 0
                target.raw.execute("BEGIN")
                for batch in read_rows(db, table, columns):
                    insert_sqlite(target, table, columns, batch)
                    n += len(batch)
                    # The job's page shows the rows copied so far.
                    if progress:
                        progress(table.name, n)
                # One transaction a table: SQLite writes its file once for all its rows.
                target.raw.execute("COMMIT")
                counts[table.name] = n
        for statement in schema.create("sqlite", tables=[t.name for t in tables], tables_too=False, seeds=False):
            target.raw.execute(statement)
        if target.raw.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MoveError("damaged", path)
    finally:
        target.close()
    return counts


def network_insert(db, table, columns, rows):
    """rows into a network database's table in INSERTs of INSERT_ROWS rows each, or of INSERT_TEXT where those are longer, ids and row numbers
    included."""
    q = db.q
    names = ", ".join(q(c) for c in columns)
    one = "(" + ", ".join("%s" for _ in columns) + ")"
    start = 0
    while start < len(rows):
        # (A row that is longer alone goes alone.)
        end, text = start, 0
        while end < len(rows) and end - start < INSERT_ROWS:
            text += sum(len(v) for v in rows[end] if isinstance(v, (str, bytes)))
            if text > INSERT_TEXT and end > start:
                break
            end += 1
        part = rows[start:end]
        statement = f"INSERT INTO {q(table.name)} ({names}) VALUES " + ", ".join(one for _ in part)
        db._raw(statement, [v for r in part for v in r])
        start = end


def set_identities(db, tables):
    """PostgreSQL's identities past the highest id each table holds after rows with their own ids came in (else the next
    id would be one a copied row holds). MySQL's AUTO_INCREMENT follows explicit ids by itself."""
    if db.dialect != "pgsql":
        return
    for table in tables:
        column = table.auto().name if table.auto() else ("rowid" if table.has_rowid_column("pgsql") else None)
        if column is None:
            continue
        name, col = db.q(table.name), db.q(column)
        db._raw(f"SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE((SELECT MAX({col}) FROM {name}), 0) + 1, false)",
                [name, column])


def snapshot_tables(snap):
    """The tables a snapshot file holds."""
    return {r[0] for r in snap.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def fill(db, snap, tables, progress=None):
    """Every row of tables in db made exactly the snapshot's (snap: a sqlite3 connection to the snapshot): each table's
    rows deleted (DELETE: MySQL's TRUNCATE commits) and the snapshot's put in, ids and row numbers included; BoardStamp
    the snapshot's number (on its first row elsewhere, the others 0). In the caller's transaction."""
    have = snapshot_tables(snap)
    counts = {}
    for table in tables:
        if table.name not in have:
            raise MoveError("not_in_snapshot", table.name, table=table.name)
        if table.name == "BoardStamp":
            n = snap.execute("SELECT SUM(n) FROM BoardStamp").fetchone()[0] or 0
            if db.dialect == "sqlite":
                db._raw_sqlite("DELETE FROM BoardStamp")
                db.raw.execute("INSERT INTO BoardStamp (n) VALUES (?)", (int(n),))
            else:
                db._raw(f"UPDATE {db.q('BoardStamp')} SET {db.q('n')} = CASE WHEN {db.q('slot')} = 0 THEN %s ELSE 0 END",
                        [int(n)])
            counts[table.name] = 1
            continue
        # The snapshot's columns, named alike on the target (a column only the network databases have, such as a derived
        # one, keeps its default there).
        columns = table.data_columns("sqlite")
        if db.dialect == "sqlite":
            db._raw_sqlite(f"DELETE FROM {table.name}")
        else:
            db._raw(f"DELETE FROM {db.q(table.name)}")
        cur = snap.execute("SELECT " + ", ".join(columns) + f" FROM {table.name} ORDER BY " +
                           ", ".join(table.order("sqlite")))
        n = 0
        # The snapshot read in batches, so that a table of a million plays never sits in memory whole.
        while True:
            batch = [tuple(r) for r in cur.fetchmany(READ_BATCH)]
            if not batch:
                break
            if db.dialect == "sqlite":
                insert_sqlite(db, table, columns, batch)
            else:
                # The same columns in the same order (rowid first where the table keeps it).
                network_insert(db, table, columns, batch)
            n += len(batch)
            # The job's page shows the rows loaded so far.
            if progress:
                progress(table.name, n)
        counts[table.name] = n
    # The next id each table hands out is past the ones that came in with their own.
    set_identities(db, tables)
    return counts


def open_snapshot(path):
    """A read of a snapshot file, its texts read leniently (an older server's name with bytes that are no UTF-8)."""
    snap = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True)
    snap.text_factory = lambda raw: raw.decode("utf-8", "replace")
    return snap


def load(db, path, whole=True, progress=None, tables=None, guarded=True):
    """A snapshot's rows into db, nothing kept back (a move: the new database becomes this server's data), under the
    restore guard (every other writer waits). whole: every table but the process' own, else a backup's; tables: those of
    them alone, by name. guarded=False: in a transaction of the database's own, without the layer's guards: a move's copy
    again while the source's writes are held, where nothing else writes to the database a move goes to, and where on one
    PostgreSQL database with two schemas the target's guard is the very one the hold keeps (it would wait for itself).
    Returns the rows by table."""
    schema = schema_of(db)
    copied = [t for t in copied_tables(schema, whole) if tables is None or t.name in tables]
    snap = open_snapshot(path)

    def work(tx):
        if whole and tables is None:
            # A move's whole copy: the server that starts on it next waits for no lease an earlier run left there.
            forget_leases(tx)
        return fill(tx, snap, copied, progress)

    try:
        if guarded:
            return db.write("restore", work)
        return unguarded(db, work)
    finally:
        snap.close()


def unguarded(db, work):
    """work(db) in one transaction of the database's own (SQLite's write lock, a network database's BEGIN), committed at
    its end or rolled back, without the layer's guards (load()'s guarded=False). The work runs the layer's own raw
    statements (fill())."""
    if db.dialect == "sqlite":
        db._raw_sqlite("BEGIN IMMEDIATE")
    elif db.dialect == "pgsql":
        db._raw("BEGIN")
    else:
        db._raw("START TRANSACTION")
    try:
        out = work(db)
        if db.dialect == "sqlite":
            db._raw_sqlite("COMMIT")
        else:
            try:
                db.raw.commit()
            except Exception as e:  # The driver's errors, whatever their class.
                raise db._error(e) from e
    except BaseException:
        db._rollback()
        raise
    return out


# ------------------------------------------------------------------------------------------------ the keep rules

def table_rows(db, name, order=None):
    """Every row of a table as dicts of its columns (rowid with them where the table keeps it), [] when the database
    has no such table (one from before it)."""
    schema = schema_of(db)
    table = schema.table(name)
    columns = table.data_columns(db.dialect if db.dialect != "sqlite" else "sqlite")
    names = {c: "rowid" if c == "rowid" and db.dialect == "sqlite" else db.q(c) for c in columns}
    by = f" ORDER BY {order}" if order else ""
    try:
        if db.dialect == "sqlite":
            # The file of a server that was not started with this release yet has not what the release adds: each such column is
            # what it starts as. (A network database is at this release before anything of it is read.)
            there = {r[1] for r in db.raw.execute(f"PRAGMA table_info({db.q(name)})")} | {"rowid"}
            names.update({c: table.column(c).default or "NULL" for c in columns if c not in there})
        rows = db.rows(f"SELECT {', '.join(names.values())} FROM {db.q(name)}{by}")
    except (DbError, sqlite3.Error) as e:
        # A damaged file's rows are not none: nothing made of them may pass for what the server holds.
        if db.dialect == "sqlite" and sqlite_file_module.says_damaged(e):
            raise db._error(e) from e
        return []
    return [dict(zip(columns, tuple(r))) for r in rows]


def put_rows(db, name, rows):
    """A table's rows made exactly rows (dicts of columns; a column a row lacks is NULL): its own deleted first."""
    schema = schema_of(db)
    table = schema.table(name)
    columns = table.data_columns(db.dialect if db.dialect != "sqlite" else "sqlite")
    db.execute(f"DELETE FROM {db.q(name)}")
    if not rows:
        return
    names = ", ".join("rowid" if c == "rowid" and db.dialect == "sqlite" else db.q(c) for c in columns)
    marks = ", ".join("?" for _ in columns)
    db.executemany(f"INSERT INTO {db.q(name)} ({names}) VALUES ({marks})", [tuple(r.get(c) for c in columns) for r in rows])


def has_players(db):
    """True when db holds a player of the game (the server's own check aside); False for none or no such table."""
    try:
        return db.value("SELECT 1 FROM Member WHERE udid IS NOT ? AND guid IS NOT NULL LIMIT 1", (CHECK_UDID,)) is not None
    except DbError:
        return False


def has_plays(db):
    """True when db holds a play (a best or a logged play): a server that was played on is no new one, whatever else it
    holds; False for none or no such table."""
    for table in ("PlayLog", "Play"):
        try:
            if db.value(f"SELECT 1 FROM {db.q(table)} LIMIT 1") is not None:
                return True
        except DbError:
            continue
    return False


def anyone_was_here(db):
    """True when a player's number was ever handed out but to the server's own check: a server whose players were all deleted (a season
    started over) is no new one."""
    try:
        check = db.value("SELECT MAX(id) FROM Member WHERE udid = ?", (CHECK_UDID,))
    except DbError:
        check = None
    return numbers_handed_out(db) > int(check or 0)


def numbers_handed_out(db):
    """The highest player number db shows was handed out (account.php's odq_numbers_seen: MemberNumber, Member's ids,
    the numbers sign-ins and site accounts name), 0 for none; a table or a column it does not have counts as nothing."""
    highest = 0
    for statement in ("SELECT MAX(last) FROM MemberNumber", "SELECT MAX(id) FROM Member", "SELECT MAX(guid) FROM SignIn",
                      "SELECT MAX(guid) FROM SiteUser"):
        try:
            seen = db.value(statement)
        except DbError:
            continue
        # A number kept as text (Member's columns are text in older databases) counts as the number it is.
        try:
            highest = max(highest, int(seen or 0))
        except (TypeError, ValueError):
            pass
    return highest


def players_in(db):
    """db's game players as a sign-in names them: (account, player) pairs, Member's puid and guid as text."""
    try:
        return {(str(puid), str(guid)) for puid, guid in
                db.rows("SELECT puid, guid FROM Member WHERE puid IS NOT NULL AND guid IS NOT NULL")}
    except DbError:
        return set()


def sign_ins_of(rows, players):
    """The sign-ins among rows whose player the restored database has: its account there, and once the game's login named
    the player, that account's player the same. Any other would sign for nobody, or for whoever the server then gives that
    player's number (admin/backups.py sign_ins_of)."""
    accounts = {puid for puid, _ in players}
    kept = []
    for row in rows:
        puid, guid = str(row["puid"]), row["guid"]
        # A sign-in the game's login has not taken yet names its account alone.
        if puid in accounts and (guid is None or (puid, str(guid)) in players):
            kept.append(row)
    return kept


def only_signed_in(account, tokens):
    """Whether an account of SiteUser is nothing but what a person's first sign-in through a sign-in provider made of them: no
    password, no player of the game, no API token, and nothing that was set on it by hand (admin rights, switched off).
    Their next sign-in would make the same again, so it is no account of the server's own: a server that
    anybody visited before its restore is as new as one that nobody did."""
    by_hand = account["admin"] and account["admin_until"] is None
    return (str(account["pass"]).startswith("external:") and account["guid"] is None and not account["off"] and not by_hand
            and not any(str(t["admin"]).lower() == str(account["name"]).lower() and not t["owner"] for t in tokens))


def read_kept(live):
    """What of the live server a restored database keeps, read from live (admin/backups.py's rules): the API's tokens, the
    sign-in providers, the accounts (None when there is none of the server's own: the backup's then stay) with whose person
    each is at a provider, the accounts that first sign-ins made where it has no other (only_signed_in()), the webhooks,
    whether the server has nobody (no account, player or play: it takes the backup's sign-in providers and game sign-ins then) and
    whether nobody ever was there (a new one, which takes the backup's webhooks where it has none, its API tokens and its broadcast
    switches and settings too: where a season was started over, those are the owner's of today), the game's sign-ins in their order,
    the broadcast switches and settings, ServerState's rows but the notice, the highest player number handed out, the change
    number, and every table a backup leaves out (the keys, the sessions: a restore signs nobody out)."""
    tokens = table_rows(live, "ApiToken")
    there = table_rows(live, "SiteUser")
    accounts = there if any(not only_signed_in(a, tokens) for a in there) else None
    hooks = table_rows(live, "Webhook")
    private = {t.name: table_rows(live, t.name) for t in schema_of(live).tables
               if not t.backup and t.name not in schema_module.PROCESS_TABLES and t.on(live.dialect)}
    # Webhooks say nothing of that: they stay where the players and their records were deleted, and a new server's owner may
    # add one before the restore.
    empty = accounts is None and not has_players(live) and not has_plays(live)
    return {
        "tokens": tokens,
        "providers": table_rows(live, "IdentityProvider"),
        "accounts": accounts,
        "signed_in": [] if accounts else there,
        "links": table_rows(live, "IdentityLink"),
        "webhooks": hooks,
        "empty": empty,
        "new": empty and not anyone_was_here(live),
        "sign_ins": table_rows(live, "SignIn", order="rowid" if live.dialect == "sqlite" else live.q("rowid")),
        "switches": table_rows(live, "LiveSwitch"),
        "settings": table_rows(live, "LiveSetting"),
        "state": [r for r in table_rows(live, "ServerState") if r["name"] not in BACKUP_STATE],
        "number": numbers_handed_out(live),
        "stamp": board_stamp(live),
        "private": private,
    }


def live_file(path):
    """What a restore does with the SQLite file it is about to replace: (how it is, as sqlite_file.state() says it; read_kept() of a
    whole one). Nothing is kept of one that is damaged or not there. Both command lines and the admin pages ask here."""
    state, why = sqlite_file_module.state(path)
    if state in ("none", "damaged"):
        return state, KEPT_NOTHING
    if state != "ok":
        # One that only cannot be read now holds everything still: it is no file to put another in the place of.
        raise MoveError(state, why)
    from .settings import DbSettings
    live = db_module.connect(DbSettings("sqlite", path=path), "restore", timed=False)
    try:
        return state, read_kept(live)
    finally:
        live.close()


# What a damaged live database (set aside) leaves to keep: nothing; the backup's accounts, webhooks, tokens, sign-in
# providers, sign-ins and broadcast switches then stay.
KEPT_NOTHING = {"tokens": [], "providers": [], "accounts": None, "signed_in": [], "links": [], "webhooks": [], "empty": True, "new": True, "sign_ins": [],
                "switches": [], "settings": [], "state": [], "number": 0, "stamp": 0, "private": {}}


def put_tokens(db, kept):
    """The API's tokens today's, and only them: an old backup brings back no token revoked since and ends none made since.
    A new server (a new PC, the new database of a move by backup and restore, a damaged one set
    aside) keeps the backup's, with any made here since beside them (the one a restore through the API was asked with):
    else the owner's tokens would be lost by the move. But for those that were ended here, which stay so."""
    if kept["new"]:
        ended = {r["name"][len(TOKEN_ENDED):] for r in kept["state"] if r["name"].startswith(TOKEN_ENDED)}
        not_theirs = {r["id"] for r in kept["tokens"]} | ended
        put_rows(db, "ApiToken", [r for r in table_rows(db, "ApiToken") if r["id"] not in not_theirs] + kept["tokens"])
        return
    put_rows(db, "ApiToken", kept["tokens"])


def provider_settings(row):
    """A sign-in provider's settings whole, as its row keeps them (what it leaves out is as a new one has it)."""
    # Here, as these modules read the database with this package's own.
    from ..signin import presets
    return {**presets.of_kind(row["kind"]), **json.loads(row["settings"] or "{}")}


def same_providers(theirs, ours):
    """Which of the backup's sign-in providers are ones of this server's, by their ids: {the backup's: this server's}. The same id,
    or the very same service set up again here (the same issuer and client, the same directory): a person is the same one there,
    so two of it would show two buttons and make a second account of everybody."""
    from ..signin import providers
    out = {r["id"]: r["id"] for r in theirs if r["id"] in {o["id"] for o in ours}}
    for r in theirs:
        if r["id"] not in out:
            here = next((o["id"] for o in ours if o["kind"] == r["kind"] and providers.same_service(r["kind"], provider_settings(r), provider_settings(o))), None)
            if here is not None:
                out[r["id"]] = here
    return out


def put_providers(db, kept):
    """The sign-in providers today's, as the API's tokens are: an old backup brings back no provider removed since, and turns
    none on again that was switched off since. A server with nothing of its own yet keeps the backup's with the ones made here
    before them, and of one that both have (same_providers()) this server's: its name, its secret that opens here, its return
    address that is registered. The backup's secrets are encrypted with its server's key, which no backup holds: on another
    server they are typed again (signin/secrets.py). Returns ({a provider's id in the backup: its id here} of those that are one,
    the names of the backup's that did not come, [[a name in the backup, its new one here]])."""
    theirs, ours = table_rows(db, "IdentityProvider"), sorted(kept["providers"], key=lambda r: (r["position"], r["id"]))
    same = same_providers(theirs, ours)
    others = sorted((r for r in theirs if r["id"] not in same), key=lambda r: (r["position"], r["id"]))
    if kept["accounts"] is None:
        # The people are the backup's then, each known by what its directory's setting says never changes of one.
        for r in theirs:
            here = next((o for o in ours if o["id"] == same.get(r["id"])), None)
            if here is not None and r["kind"] == "ldap":
                mine, known = provider_settings(here), provider_settings(r)["attr_id"]
                if mine["attr_id"].lower() != known.lower():
                    here["settings"] = json.dumps({**mine, "attr_id": known}, ensure_ascii=False, separators=(",", ":"))
                    # What a sign-in here knew people by is another thing: those are nobody's any more.
                    kept["links"] = [link for link in kept["links"] if link["provider"] != here["id"]]
    if not kept["empty"]:
        put_rows(db, "IdentityProvider", ours)
        return same, [r["name"] for r in others], []
    named = []
    for r in others:
        rest = ours + [o for o in others if o is not r]
        # Two with one return address would be taken for each other: the one made here is in use.
        ends = {o["callback"] for o in rest}
        if r["callback"] and r["callback"] in {o["callback"] for o in ours}:
            base = re.sub(r"-\d+\Z", "", r["callback"])[:36]
            r["callback"] = next(end for end in (f"{base}-{n}" for n in range(2, 1000)) if end not in ends)
        # Nor can two with one name be told apart, by the people at their buttons and by the command line.
        names = {o["name"].casefold() for o in rest}
        if r["name"].casefold() in names:
            was, base = r["name"], re.sub(r" \d+\Z", "", r["name"])[:36]
            r["name"] = next(name for name in (f"{base} {n}" for n in range(2, 1000)) if name.casefold() not in names)
            named.append([was, r["name"]])
    put_rows(db, "IdentityProvider", [dict(r, position=i) for i, r in enumerate(ours + others)])
    return same, [], named


def joined(account, here):
    """An account of the backup's whose person signed in on this server before the restore (here: the account that made): the
    backup's, with what that sign-in settled. The rights that the service's rules gave are today's, the ones given by hand the
    backup's; and where it has the same ID and no password in both, they stay signed in."""
    row = dict(account, signed_in_at=max(account["signed_in_at"] or 0, here["signed_in_at"] or 0) or None)
    if not account["admin"] or account["admin_until"] is not None:
        row.update({k: here[k] for k in ("admin", "admin_by", "admin_until")})
    if str(account["pass"]).startswith("external:") and str(account["name"]).lower() == str(here["name"]).lower():
        row.update({"pass": here["pass"], "signed_out_at": here["signed_out_at"]})
    return row


def put_accounts(db, kept, same):
    """The site's accounts today's (an account deleted since stays deleted, a password changed since stays changed), and whose
    person each is at a provider with them. A server with none of its own (a new PC, a damaged database set aside, one where
    people only signed in through a service) keeps the backup's, or a move would leave every player out: a person who signed in
    here has the backup's account again, and who is not in the backup keeps the one the sign-in made, unless somebody there has
    its ID. Only links whose provider and account the restored database has: one to a provider that is gone names nobody, and one
    to an account that is gone would give it to whoever takes that ID next. same: put_providers'. Returns how many accounts of
    the backup did not come."""
    theirs, here = table_rows(db, "SiteUser"), {r["id"] for r in table_rows(db, "IdentityProvider")}
    # A site account's ID is the same in any letter case, as its column compares it.
    id_of = lambda name: str(name).lower()
    if kept["accounts"]:
        rows, links = kept["accounts"], kept["links"]
        left = len({id_of(r["name"]) for r in theirs} - {id_of(r["name"]) for r in rows})
    else:
        # The backup's services may go by the ids of this server's own: so do their people, and the rights they gave.
        rows = [dict(r, admin_by=same.get(r["admin_by"], r["admin_by"])) for r in theirs]
        at = {id_of(r["name"]): i for i, r in enumerate(rows)}
        # The newest first: where two services of the backup are one here, a person's last account there is theirs.
        links = sorted((dict(r, provider=same.get(r["provider"], r["provider"])) for r in table_rows(db, "IdentityLink")),
                       key=lambda r: (r["last_at"] or 0, r["made_at"]), reverse=True)
        whose = {}
        for r in links:
            whose.setdefault((r["provider"], r["subject"]), at.get(id_of(r["account"])))
        for one in kept["signed_in"]:
            people = [r for r in kept["links"] if id_of(r["account"]) == id_of(one["name"])]
            found = next((i for r in people if (i := whose.get((r["provider"], r["subject"]))) is not None), None)
            if found is not None:
                rows[found] = joined(rows[found], one)
            elif people and id_of(one["name"]) not in at:
                at[id_of(one["name"])] = len(rows)
                rows.append(one)
                links += people
        left = 0
    put_rows(db, "SiteUser", rows)
    names, people, taken = {id_of(r["name"]) for r in rows}, [], set()
    for r in links:
        # A person has one account, and an account one person at a service.
        keys = {(r["provider"], "person", r["subject"]), (r["provider"], "account", id_of(r["account"]))}
        if r["provider"] in here and id_of(r["account"]) in names and not keys & taken:
            people.append(r)
            taken |= keys
    put_rows(db, "IdentityLink", people)
    return left


def unread_secrets(db):
    """The sign-in providers of a restored database whose secrets do not open with the key it has, or not for the address it has, in
    their order: [{"name", "secrets": [each one's name]}]. They are typed again before anybody signs in there: no backup holds the key."""
    from ..signin import providers
    from ..signin import secrets as sealing
    key, out = str(db.value("SELECT secret FROM ServerKey WHERE name = ?", (sealing.KEY,)) or ""), []
    for r in sorted(table_rows(db, "IdentityProvider"), key=lambda r: (r["position"], r["id"])):
        settings = provider_settings(r)
        shut = [name for name, text in json.loads(r["secrets"] or "{}").items()
                if text and not sealing.opens(key, r["id"], name, text, providers.sent_to(r["kind"], settings, name))]
        if shut:
            out.append({"name": r["name"], "kind": r["kind"], "secrets": shut})
    return out


def put_webhooks(db, kept):
    """The webhooks today's (a webhook deleted since posts nothing more), or the backup's on a new server with no webhook
    either; the loop's memory and queue gone either way, so that nothing restored is sent again."""
    if kept["webhooks"] or not kept["new"]:
        put_rows(db, "Webhook", kept["webhooks"])
    for name in ("WebhookMessage", "WebhookState", "WebhookTop"):
        db.execute(f"DELETE FROM {db.q(name)}")


def put_sign_ins(db, kept):
    """The game's sign-ins today's, of the players the restored database has (sign_ins_of), in their order: every game
    signed in goes on signing as it did, and none signs for a player the backup does not have. A server with nothing of
    its own yet and no game signed in to it keeps the backup's sign-ins (its players' games go on signing after a move),
    of the players it has."""
    if kept["empty"] and not kept["sign_ins"]:
        put_rows(db, "SignIn", sign_ins_of(table_rows(db, "SignIn", order="rowid" if db.dialect == "sqlite" else db.q("rowid")),
                                           players_in(db)))
        return
    put_rows(db, "SignIn", sign_ins_of(kept["sign_ins"], players_in(db)))


def put_numbers(db, kept):
    """The highest player number handed out never taken back: the larger of the restored database's and today's
    (MemberNumber), so that a number handed out since is never handed out again."""
    highest = max(numbers_handed_out(db), int(kept["number"] or 0))
    db.execute("DELETE FROM MemberNumber")
    db.execute("INSERT INTO MemberNumber (last) VALUES (?)", (highest,))


def put_live(db, kept):
    """Who is shown live, and the broadcasts' settings, today's: an old backup starts nobody broadcasting and never turns
    broadcasts on. A new server keeps the backup's switches and settings: they are its own then (a
    move by a backup and its restore). What such a server holds of them is no choice of anyone's: the settings' first
    rows its pages write at their first look (broadcasts off), no switch without a player."""
    if not kept["new"]:
        put_rows(db, "LiveSwitch", kept["switches"])
        put_rows(db, "LiveSetting", kept["settings"])


def put_state(db, kept):
    """ServerState today's (the address records, the admin pages' settings, the database's id), the backup's notice
    with them. A server with none to keep (its database gone or damaged) has the backup's id, or a new one where the
    backup has none: without an id no cache is used, and no copy of this server's data is told from another server's."""
    restored = [r for r in table_rows(db, "ServerState") if r["name"] == "db_id"]
    # The restored rows but the backup's own (the notice) go; today's take their place.
    db.execute("DELETE FROM ServerState WHERE name <> ?", BACKUP_STATE)
    state = list(kept["state"])
    if not any(r["name"] == "db_id" for r in state):
        state += restored or [{"name": "db_id", "value": json.dumps(secrets.token_hex(8)), "changed_at": int(time.time())}]
    db.executemany("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, ?)",
                   [(r["name"], r["value"], r["changed_at"]) for r in state])


def put_private(db, kept):
    """The tables a backup leaves out, today's: the keys, the admin pages' sessions, the throttles, the one-time links and
    values (a restore signs nobody out and brings back no key). Only where the restored copy replaces the live file
    (SQLite): a network database's restore never touches them."""
    for name, rows in kept["private"].items():
        put_rows(db, name, rows)


def move_stamp(db, kept):
    """The rankings' change number past every number the live database used: every row set past it (SQLite's one;
    elsewhere the sum is then higher still), so that no board the server kept before the restore is taken for the
    restored data (ranking.php odq_kept())."""
    db.execute("UPDATE BoardStamp SET n = max(n, ?) + ?", (int(kept["stamp"] or 0), STAMP_MARGIN))


def put_kept(db, kept, in_place=False):
    """The restored database given what the live server keeps (read_kept()): in db's transaction. in_place: db is the
    live database itself (a network database's restore), whose tables a backup leaves out were never touched. Returns what the
    owner has to know of it: {"accounts_left": how many accounts of the backup did not come, as this server has its own,
    "providers_left": the names of its sign-in providers that did not, "providers_named": [[name in the backup, name here]],
    "secrets": unread_secrets()}."""
    kept = dict(kept)
    put_tokens(db, kept)
    same, providers_left, named = put_providers(db, kept)
    # After them: a link stays only with its provider and its account.
    left = put_accounts(db, kept, same)
    put_webhooks(db, kept)
    # After the accounts and before the numbers: the sign-ins kept are those of the restored database's players.
    put_sign_ins(db, kept)
    put_numbers(db, kept)
    put_live(db, kept)
    put_state(db, kept)
    if not in_place:
        put_private(db, kept)
    move_stamp(db, kept)
    # After the keys.
    return {"accounts_left": left, "providers_left": providers_left, "providers_named": named, "secrets": unread_secrets(db)}


def restore_into(db, path, progress=None):
    """A backup's snapshot (already brought to the schema's version: php setup-db.php --snapshot) restored into a
    network database, in one transaction under the restore guard: today's rows to keep read, every backup table's rows
    replaced by the snapshot's, today's put back by the keep rules, the tables a backup leaves out untouched, the
    identities and the change number past the live ones. Every other writer waits at its own guard meanwhile. Returns
    the rows by table and what the owner has to know of it (put_kept())."""
    if db.dialect == "sqlite":
        raise MoveError("not_network", "a SQLite restore swaps the file (admin/backups.py)")
    schema = schema_of(db)
    version = db.schema_version()
    if version != schema.version:
        # Every table the keep rules read must be there: the database is migrated first (the server's start does it).
        raise MoveError("older" if (version or 0) < schema.version else "newer", str(version))
    tables = copied_tables(schema, whole=False)
    snap = open_snapshot(path)

    def work(tx):
        # Today's rows read under the restore guard: nothing writes between this look and the restore's end.
        kept = read_kept(tx)
        counts = fill(tx, snap, tables, progress)
        said = put_kept(tx, kept, in_place=True)
        # Again: the keep rules put rows back with their own ids (the sign-ins' row numbers).
        set_identities(tx, tables)
        return counts, said

    try:
        return db.write("restore", work)
    finally:
        snap.close()


# ------------------------------------------------------------------------------------------------ the canonical dump

def sort_key(row, places):
    """A row's place in the dump: its key's values compared as SQLite orders values of mixed kinds (NULL, then numbers,
    then texts by their code points, which is their UTF-8 bytes' order, then bytes)."""
    out = []
    for p in places:
        v = row[p]
        # Each value as (its kind's rank, itself): values of two kinds never meet in a comparison.
        if v is None:
            out.append((0, 0))
        elif isinstance(v, (int, float)):
            out.append((1, v))
        elif isinstance(v, str):
            out.append((2, v))
        else:
            out.append((3, bytes(v)))
    return tuple(out)


def typed(table, columns, row):
    """A row in the schema's types for the dump: a real column's whole numbers as floats (SQLite keeps 5 as 5.0 there,
    a driver may give 5), bytes as text of their UTF-8 (read leniently)."""
    out = []
    for name, v in zip(columns, row):
        # The rowid is no column of the schema's: an int as it is.
        col = table.column(name)
        if col is not None and col.is_real() and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        elif isinstance(v, (bytes, bytearray, memoryview)):
            v = bytes(v).decode("utf-8", "replace")
        out.append(v)
    return out


def dumped_tables(schema):
    """The tables a dump holds: the schema's, but the process' own."""
    return [t for t in schema.tables if t.name not in schema_module.PROCESS_TABLES]


def table_lines(db, table, columns):
    """A table's rows in the dump's order as their typed values (typed()): a whole-number key in the database's order,
    which is every database's; any other sorted here, so that no collation's order counts."""
    key = table.order("sqlite")
    places = [columns.index(k) for k in key]
    numbers = all(k == "rowid" or (table.column(k) is not None and table.column(k).is_int()) for k in key)
    if numbers:
        for batch in read_rows(db, table, columns):
            for row in batch:
                yield typed(table, columns, row)
        return
    rows = [row for batch in read_rows(db, table, columns) for row in batch]
    rows.sort(key=lambda r: sort_key(r, places))
    for row in rows:
        yield typed(table, columns, row)


def hidden(value):
    """A secret value as a dump for support gives it: the SHA-256 of its JSON (None stays None), the same for the same
    value on every database."""
    if value is None:
        return None
    return "sha256:" + hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


def row_line(values):
    """A row of the dump as its line (JSON, UTF-8 as it is, no spaces)."""
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def dump_lines(db, secrets=True, tables=None):
    """The canonical dump's lines, table by table: the dump's own first line, then for each table a line naming it and
    its columns, then its rows, each as JSON (ints as ints, reals as reals, text as UTF-8 text, NULL as null), in its
    key's order (table_lines); BoardStamp as its sum. secrets=False (a dump for support): no secret of the server's in it,
    each by its digest alone (SECRET_COLUMNS), so that two dumps of the same data still hold the same bytes. tables: those
    tables alone, by name (a move's look at the ones it copied again)."""
    schema = schema_of(db)
    yield json.dumps({"opendmtq-dump": DUMP_FORMAT, "schema": db.schema_version()})
    for table in dumped_tables(schema):
        if tables is not None and table.name not in tables:
            continue
        if table.name == "BoardStamp":
            yield json.dumps({"table": "BoardStamp", "sum": board_stamp(db)})
            continue
        columns = table.data_columns("sqlite")
        if not secrets and not table.backup:
            # A table of secrets (its keys, its sessions, links and values shown once): its rows' count and digest.
            h = hashlib.sha256()
            n = 0
            for values in table_lines(db, table, columns):
                h.update(row_line(values).encode("utf-8") + b"\n")
                n += 1
            yield json.dumps({"table": table.name, "columns": columns, "rows": n, "sha256": h.hexdigest()})
            continue
        yield json.dumps({"table": table.name, "columns": columns})
        hide = [] if secrets else [i for i, c in enumerate(columns) if c in SECRET_COLUMNS.get(table.name, ())]
        for values in table_lines(db, table, columns):
            for i in hide:
                values[i] = hidden(values[i])
            yield row_line(values)


def dump(db, out, secrets=False):
    """The canonical dump written to out (a text file), one line each; two databases hold the same data when their dumps
    are byte-identical. The server's secrets by their digests alone unless secrets (dump_lines): what a dump for support
    (./opendmtq db dump, GET /server/database/dump) holds. Returns the lines written."""
    n = 0
    with consistent_read(db):
        for line in dump_lines(db, secrets):
            out.write(line + "\n")
            n += 1
    return n


def digests(db, tables=None):
    """The dump's SHA-256 by table ("" for the dump's first line), and its rows by table: what a move compares. tables:
    those tables alone, by name, without the dump's first line (it is the whole database's: its schema's version, which
    a snapshot of some tables alone does not hold)."""
    hashes, rows = {}, {}
    current, h = None, None
    with consistent_read(db):
        for line in dump_lines(db, tables=tables):
            # A line of the dump's own or a table's starts a part (an object); a row is an array.
            if line.startswith("{"):
                if current is not None:
                    hashes[current] = h.hexdigest()
                current = json.loads(line).get("table", "")
                h = hashlib.sha256()
                rows[current] = 0
            else:
                rows[current] += 1
            h.update(line.encode("utf-8") + b"\n")
    hashes[current] = h.hexdigest()
    if tables is not None:
        hashes.pop("", None)
        rows.pop("", None)
    return hashes, rows


def compare(source, target, tables=None):
    """Raises MoveError(differ) naming the first table whose dump differs between the two databases (tables: of those
    alone, by name)."""
    a, a_rows = digests(source, tables)
    b, b_rows = digests(target, tables)
    for name in list(a) + [n for n in b if n not in a]:
        if a.get(name) != b.get(name):
            raise MoveError("differ", f"{name}: {a_rows.get(name)} rows against {b_rows.get(name)}", table=name or "-")
    return a_rows


# ------------------------------------------------------------------------------------------------ a move's checks

def check_source(db, dialect):
    """The values a database of dialect would refuse or keep otherwise, in db (a SQLite source: the network databases
    take only values of their columns' types): texts longer than their key's length (the move stops before anything is
    written, the rows named), numbers that are none (a text in a number's column), and the texts that are no UTF-8 (stored
    with U+FFFD for each bad byte, as the start's own repair does for names: counted for the move's log). Returns
    {"too_long": [(table, column, key, start)], "bad_value": [(table, column, key, start)], "not_utf8": n}."""
    report = {"too_long": [], "bad_value": [], "not_utf8": 0}
    if db.dialect != "sqlite":
        return report
    schema = schema_of(db)
    have = {r[0] for r in db.raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    # The file read again with texts as their bytes, so that a text that is no UTF-8 is seen as such.
    raw = sqlite3.connect(f"file:{urllib.parse.quote(db.settings.path)}?mode=ro", uri=True)
    raw.text_factory = bytes
    try:
        for table in copied_tables(schema, whole=True):
            if table.name not in have:
                continue
            key = ", ".join(table.order("sqlite"))
            for col in table.columns_on("sqlite"):
                if col.is_derived():
                    continue
                limit = col.max_length()
                if limit and dialect != "sqlite":
                    for row in raw.execute(f"SELECT {key}, {col.name} FROM {table.name} WHERE length({col.name}) > ?",
                                           (limit,)):
                        report["too_long"].append((table.name, col.name, start_of(row[:-1]), start_of([row[-1]])))
                if col.is_int() or col.is_real():
                    allowed = ("'integer'", "'null'") if col.is_int() else ("'integer'", "'real'", "'null'")
                    for row in raw.execute(f"SELECT {key}, {col.name} FROM {table.name} "
                                           f"WHERE typeof({col.name}) NOT IN ({', '.join(allowed)})"):
                        report["bad_value"].append((table.name, col.name, start_of(row[:-1]), start_of([row[-1]])))
                if col.is_text():
                    for (value,) in raw.execute(f"SELECT {col.name} FROM {table.name} WHERE typeof({col.name}) = 'text'"):
                        try:
                            value.decode("utf-8")
                        except UnicodeDecodeError:
                            report["not_utf8"] += 1
    finally:
        raw.close()
    return report


def start_of(values):
    """A row's key or a value as the move's check names it: its first characters, bytes read leniently."""
    parts = []
    for v in values:
        if isinstance(v, bytes):
            v = v.decode("utf-8", "replace")
        parts.append(str(v)[:40])
    return ", ".join(parts)


def holdings(db):
    """What of a server's own db holds: its game players (the server's own check aside), plays, site accounts and
    webhooks, each a count (0 for a table it does not have). A database that holds none of them holds no server's data:
    what the migrations make with it (its keys, its id, the settings' first rows) is no one's yet, and a sign-in provider
    nobody has signed in through is setup, as an API token is (whoever signs in through one has an account here)."""
    out = {}
    for key, statement, params in (
            ("players", "SELECT COUNT(*) FROM Member WHERE udid IS NOT ? AND guid IS NOT NULL", (CHECK_UDID,)),
            ("plays", "SELECT COUNT(*) FROM PlayLog", ()),
            ("accounts", "SELECT COUNT(*) FROM SiteUser", ()),
            ("webhooks", "SELECT COUNT(*) FROM Webhook", ())):
        try:
            out[key] = int(db.value(statement, params) or 0)
        except DbError:
            out[key] = 0
    # A server that was played on holds plays even where its logged ones were cleared (Play keeps the bests).
    if not out["plays"] and has_plays(db):
        out["plays"] = 1
    return out


def holds_data(found):
    """True when holdings() found anything of a server's own."""
    return any(found.values())


# ServerState's rows that tell where a server ran, not what its data is: the address its last start served, its move to
# another address, its move off port 80. The server's own: a server that takes another server's data as it is starts
# without them (forget_place), so that its first start notes its own address with no move from the other one's, and
# its pages and its players' site say no move of the other server's as this one's.
SERVER_PLACE = ("address", "address_moved", "port_moved")


def forget_place(db):
    """The rows of SERVER_PLACE taken out of db (another server's data, which this server now takes as it is), the leases
    its server's processes left (forget_leases), and the sign-ins under way that left for a provider from the other server's
    address: their people come back there, not here. Returns how many rows of SERVER_PLACE there were."""
    forget_leases(db)
    try:
        db.execute("DELETE FROM SignInFlow")
    except DbError:
        # A database of before that table: nobody left for a provider from it.
        pass
    marks = ", ".join("?" for _ in SERVER_PLACE)
    db.execute(f"DELETE FROM ServerState WHERE name IN ({marks})", SERVER_PLACE)
    return db.changes()


def forget_leases(db):
    """The leases in db gone: those of a server that ran there before and that this server's start on it would wait for (a
    move's restart leaves them on the database it leaves, as its hold keeps them from being given back: the worker's for
    up to 30 s, a restore's, which no backup, restore or move runs beside, for up to 60 s). Only on a database this
    server is about to start on, where no other runs (check_target)."""
    db.execute("DELETE FROM Lease")


def database_id(db):
    """db's own id (ServerState db_id, made with the database by the migrations, copied by a move with every other row),
    or None: two databases with one id hold one server's data, the one a move copied from and its copy."""
    try:
        raw = db.value("SELECT value FROM ServerState WHERE name = 'db_id'")
    except DbError:
        return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        value = raw
    return str(value) if value else None


def lease_until(db):
    """When the worker's lease on db runs out (a Unix time), or None where none is held there."""
    try:
        until = db.value("SELECT until FROM Lease WHERE name = 'worker'")
    except DbError:
        return None
    try:
        return int(until) if until is not None else None
    except (TypeError, ValueError):
        return None


def in_use(db, now=None):
    """True while a running OpenDMTQ server works on db: its worker's lease there held (renewed every 10 s for 30 s by the
    server that runs the worker, given back when it stops, run out 30 s after one that stopped without a word)."""
    now = int(time.time()) if now is None else now
    until = lease_until(db)
    return until is not None and until >= now


# How long a check watches a lease for its renewal (seconds): the worker renews its lease every 10 s at most (worker.RENEW,
# for 30 s: worker.SECONDS), so a lease not renewed in this time is a server's that stopped without giving it back.
LEASE_WATCH = 12
LEASE_SECONDS = 30


def renewed(db, watch=None, sleep=None):
    """True when the worker's lease on db is renewed while this watches (a server runs there now), False when it is not:
    given back, run out, or left by a server that stopped without giving it back (a process ended at once, or a move's
    restart whose hold kept it from giving the lease back). The watch ends as soon as the lease says which: renewed, or
    older than any running server's (its time left shorter than a renewal leaves)."""
    watch = LEASE_WATCH if watch is None else watch
    sleep = sleep or time.sleep
    first = lease_until(db)
    started = time.monotonic()
    while True:
        until = lease_until(db)
        if until is None or until < int(time.time()):
            return False
        if first is not None and until > first:
            return True
        if until - int(time.time()) < LEASE_SECONDS - watch:
            return False
        if time.monotonic() - started >= watch:
            return False
        sleep(1)


def last_address(db):
    """The address the last server that started on db served (ServerState address, which every start notes), or ""."""
    try:
        raw = db.value("SELECT value FROM ServerState WHERE name = 'address'")
    except DbError:
        return ""
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return ""
    host = value.get("host") if isinstance(value, dict) else None
    return host if isinstance(host, str) else ""


def one_database(own, db):
    """True when db is the very database the settings own name, by whatever name or address each is reached; False when it
    is another; None where it cannot be told (own does not answer, or takes no write). A lease of a random name written
    through the one is read through the other, and goes again (its time runs out within a minute should this stop here;
    no backup or move carries a lease)."""
    name = "same-" + secrets.token_hex(12)
    try:
        there = db_module.Database.connect(own, "move", timed=False)
    except DbError:
        return None
    try:
        there.execute("INSERT INTO Lease (name, holder, until, note) VALUES (?, ?, ?, ?)",
                      (name, name, int(time.time()) + 60, "same"))
        try:
            return db.value("SELECT holder FROM Lease WHERE name = ?", (name,)) == name
        finally:
            there.execute("DELETE FROM Lease WHERE name = ?", (name,))
    except DbError:
        return None
    finally:
        there.close()


def check_target(target_settings, own_id=None, here=False, own_address=None, own=None, change=False):
    """Whether a database can take this server's data (a move's first step, and the Database card's Test): it answers within
    the connect time limit, its version is supported, the account may make, change and drop a table there (and, on
    PostgreSQL, a function and citext), it takes writes, and it is empty or holds only OpenDMTQ's tables at this schema's
    version or an older one, and no other running OpenDMTQ server works on it. own_id: this server's database id
    (database_id()), which tells this server's own data (the database it runs on, a copy of it) from another server's.
    here: the database is the one this server runs on now (a change of its settings), whose worker's lease is its own.
    own_address: this server's address (PUBLIC_HOST), which tells its own data from that of a server that took it as it
    is (both have its id; every start notes its server's address there).
    own: this server's own database's settings (for_tool()), by which the same database under another name is known
    (one_database()): change=True (how that database is reached changes, a test) takes it as the one the server runs on,
    else it is refused as no other (same), as a move there would copy the data onto itself.
    Returns {"ok", "why", "detail", "dialect", "version", "ms", "schema_version", "has_data", "own", "holds", "here",
    "address"}: here whether it is the database the server runs on, address the one the last server that started there
    served, why one of the pages' reasons (refused, name, timeout, login, no_database, certificate, tls_needed, no_tls,
    old, privileges, public, read_only, other_data, newer, in_use, same), has_data whether another OpenDMTQ server's data is there
    (holdings(): players, plays, accounts, webhooks), own whether what is there is a copy of this server's own data
    instead (a move that went there before), holds the counts: another server's data is replaced only after the page or
    the command line asks, and kept in a backup first."""
    out = {"ok": False, "why": None, "detail": "", "dialect": target_settings.dialect, "version": "", "ms": None,
           "schema_version": None, "has_data": False, "own": False, "holds": {}, "here": bool(here), "address": ""}
    if target_settings.dialect == "sqlite":
        # A move back to SQLite makes its file from the snapshot; a file there already is kept aside.
        out["ok"] = True
        out["has_data"] = os.path.exists(target_settings.path)
        out["version"] = sqlite3.sqlite_version
        return out
    started = time.perf_counter()
    try:
        db = db_module.Database.connect(target_settings, "move", timed=False)
    except DbError as e:
        # Every connect failure has its reason (other when nothing says more).
        out["why"] = e.why or "other"
        out["detail"] = str(e)
        return out
    try:
        out["ms"] = round((time.perf_counter() - started) * 1000)
        out["dialect"] = db.dialect
        out["version"] = db.server_version
        if not db.supported():
            out["why"] = "old"
            return out
        if db.dialect == "sqlite":
            out["ok"] = True
            return out
        if db.read_only():
            out["why"] = "read_only"
            return out
        why = probe_rights(db)
        if why:
            out["why"] = why
            return out
        schema = schema_of(db)
        # What the database holds besides OpenDMTQ's own tables: another program's data is never replaced.
        names = set(table_names(db))
        ours = {t.name for t in schema.tables}
        others = sorted(n for n in names if n not in ours)
        if others:
            out["why"] = "other_data"
            out["detail"] = ", ".join(others[:10])
            return out
        version = db.schema_version() if "OdqSchema" in names else None
        out["schema_version"] = version
        if version is not None and version > schema.version:
            out["why"] = "newer"
            out["detail"] = str(version)
            return out
        # Whose data is there: this server's own (the database it runs on, which the Change form reaches another way,
        # or an earlier copy of its data from a move) by its database id, and where an address is noted, by the address
        # the last server that started there served. A server that took this server's data as it is shares its id, and
        # its own starts note its own address: its data is another server's, running or stopped.
        there = out["address"] = last_address(db) if "ServerState" in names else ""
        its_id = database_id(db) if "ServerState" in names else None
        mine = bool(own_id) and its_id == own_id and not (own_address and there and there != own_address)
        # The database the server runs on, reached by another name or address: one with its id that a lease written
        # through the server's own settings is read in. None: it could not be told.
        same = True if here else None
        if not here and own is not None and own.dialect != "sqlite" and "Lease" in names and its_id == (own_id or None):
            same = one_database(own, db)
        if same and not here:
            if not change:
                out["why"] = "same"
                return out
            here = out["here"] = True
        if "Lease" in names and not here and in_use(db):
            # A server works there now: neither its data replaced nor taken while it writes there. Another server's at
            # once; on this server's own data, a lease that is not renewed while the check watches is the one this server
            # left behind (a move's restart, whose hold kept it from giving it back, or a run that ended at once). A
            # renewed one where this server's own address is noted is this server's own database by another name, where
            # that could not be told above; else another server's of the same address (a copy of the install).
            if not mine or renewed(db):
                out["why"] = "same" if same is None and mine and own_address and there == own_address else "in_use"
                return out
        # What a server keeps there of its own (the migrations' keys, id and first rows are no one's yet), and whose: a
        # copy of this server's own data (an earlier move) is no other server's.
        out["holds"] = holdings(db) if "Member" in names else {}
        found = holds_data(out["holds"])
        out["own"] = bool(found and mine)
        out["has_data"] = found and not out["own"]
        out["ok"] = True
        return out
    finally:
        db.close()


def table_names(db):
    """The tables of the database db names (its own schema or search path)."""
    if db.dialect == "pgsql":
        return [r[0] for r in db._raw("SELECT table_name FROM information_schema.tables WHERE table_schema = "
                                      "current_schema() AND table_type = 'BASE TABLE'").fetchall()]
    return [r[0] for r in db._raw("SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() "
                                  "AND table_type = 'BASE TABLE'").fetchall()]


def probe_rights(db):
    """Makes, changes and drops a table of its own on the target (and on PostgreSQL a function and citext, which the
    schema needs): None when the account may, else privileges, or public on PostgreSQL 15 and later for a database the
    account does not own (CREATE in its public schema refused)."""
    name = "odq_probe_" + secrets.token_hex(4)
    q = db.q
    try:
        db._raw(f"CREATE TABLE {q(name)} (x BIGINT)")
        try:
            db._raw(f"ALTER TABLE {q(name)} ADD COLUMN y BIGINT")
            db._raw(f"CREATE INDEX {q(name + '_x')} ON {q(name)} (x)")
            db._raw(f"INSERT INTO {q(name)} (x, y) VALUES (1, 2)")
            db._raw(f"DELETE FROM {q(name)}")
        finally:
            db._raw(f"DROP TABLE {q(name)}")
        if db.dialect == "pgsql":
            db._raw(f"CREATE OR REPLACE FUNCTION {name}() RETURNS bigint LANGUAGE sql IMMUTABLE AS $$ SELECT 1::bigint $$")
            db._raw(f"DROP FUNCTION {name}()")
            db._raw("CREATE EXTENSION IF NOT EXISTS citext")
    except DbError as e:
        if db.dialect == "pgsql" and e.state == "42501" and (db.settings.schema or "public") == "public":
            owner = db._raw("SELECT pg_catalog.pg_get_userbyid(datdba) = current_user FROM pg_database "
                            "WHERE datname = current_database()").fetchone()
            return "public" if owner and not owner[0] else "privileges"
        return "privileges"
    return None


def copy(source, target, progress=None, work=None):
    """A move's copy: the source's snapshot of every table but the process' own, loaded into
    the target (already at the schema's version: its migration ran), the two canonical dumps compared. Raises MoveError
    (differ) when they are not identical; the source is never written. work: a folder for the snapshot (beside the
    backups: a database may be larger than /tmp). Returns the rows copied by table."""
    folder = tempfile.mkdtemp(prefix=".moving-", dir=work)
    path = os.path.join(folder, "dmtq.db3")
    try:
        snapshot(source, path, whole=True, progress=progress)
        counts = load(target, path, whole=True, progress=progress)
        compare(source, target)
        return counts
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        os.rmdir(folder)
