"""The Python data layer: one handle on the server's database, whichever it is (SQLite through sqlite3, MySQL and MariaDB
through PyMySQL, PostgreSQL through pg8000), as the PHP layer's OdqDb is (server/game/src/data/db.php). Every statement of
the Python parts goes through it.

    db = Database.connect(settings.from_environment(), "admin")
    db.rows("SELECT guid, nickname FROM Member WHERE udid IS NOT ?", (CHECK,))
    db.write("player:5", lambda tx: tx.execute("UPDATE PlayerState SET mpoint = mpoint + ? WHERE guid = ?", (150, 5)))
    for tx in db.attempts("player:5"):          # the same, for a block that keeps its local names
        with tx:
            tx.execute(...)

The code writes SQLite's SQL and its parameters as it does now (? or :name). On SQLite the text runs as it is written,
with sqlite3.Row rows, as today. On the network databases sql.py renders it, the parameters become the driver's, and the
values come back in SQLite's types (an int for a whole DECIMAL or numeric, a float for a fractional one, 0 or 1 for a
boolean), in Row objects that read like sqlite3.Row.

Write transactions are guarded per purpose: write(guard, work) takes SQLite's whole-file lock (BEGIN
IMMEDIATE, as now), a row of OdqLock on MySQL and MariaDB, an advisory lock on PostgreSQL, each with the global guard
shared (a restore takes it alone), at READ COMMITTED, and runs the work again on a deadlock, a lock wait or a
serialisation failure, up to five times. A write outside a transaction on a network database is a transaction of its own
under the global guard. A statement a transaction may lose runs as soft() (on PostgreSQL under a SAVEPOINT). A change of
PlayLog, Play or Member raises the rankings' change number before COMMIT (no triggers there: MySQL with its binary
log on refuses them to an account without SUPER).
"""

import decimal
import hashlib
import math
import os
import random
import re
import socket
import sqlite3
import ssl
import string
import threading
import time
import urllib.parse

from . import schema as schema_module
from . import sql as sql_module

# How often write() runs its work at most, and the wait before each new try: 2 to 10 ms times the try, at random, so that
# two transactions that met do not meet again.
TRIES = 5
PAUSE_MS = (2, 10)

# The kinds of DbError (the PHP layer's OdqDbError->kind, so that the metrics' labels are the same from both): busy,
# deadlock, lock_wait, serialization, connect (a connection that could not be made), gone (one lost after it was),
# timeout, constraint, read_only, refused (a form the rewriter has none of), lost (a transaction one of whose statements
# failed: the database keeps none of it), other. The first four may succeed when the work runs again (a busy only when it
# came before SQLite's wait ran out).
RETRYABLE = ("deadlock", "lock_wait", "serialization")
MYSQL_KINDS = {1213: "deadlock", 1205: "lock_wait", 3024: "timeout", 1969: "timeout", 1317: "timeout",
               1290: "read_only", 1792: "read_only", 1836: "read_only"}
# A MySQL or MariaDB connection gone after it was made: the server went away or ended it (2006, 2013, 2055; 4031 its
# idle limit; MariaDB's 1927 a KILL; 1053 a server shutting down).
MYSQL_GONE = (2006, 2013, 2055, 4031, 1927, 1053)
PG_KINDS = {"40P01": "deadlock", "55P03": "lock_wait", "40001": "serialization", "57014": "timeout",
            "25006": "read_only", "25P02": "lost"}
# PostgreSQL's connection ended by the server (57P01 to 57P03: a shutdown, a crash's restart, pg_terminate_backend).
PG_GONE = ("57P01", "57P02", "57P03")
# SQLite's busy (5) and locked (6): busy, run again only when it came before the busy timeout ran out (today's one wait
# of 5 s is never made longer: tests/game/lock.php).
SQLITE_BUSY = (5, 6)

# MySQL's errors by number, as SQLSTATE (PyMySQL keeps only the number), for DbError.state.
MYSQL_STATES = {1062: "23000", 1213: "40001", 1205: "HY000", 1045: "28000", 1049: "42000", 1146: "42S02",
                2003: "HY000", 2006: "HY000", 2013: "HY000"}

# The verbs of a statement that writes: changes() counts it, and alone on a network database it runs under the global
# guard (sql.verb reads the verb past comments and a WITH, as the PHP layer does).
WRITE_VERBS = ("INSERT", "UPDATE", "DELETE", "REPLACE")
# A statement's own RETURNING (the layer adds its own only where there is none).
RETURNING = re.compile(r"\bRETURNING\b", re.I)

# MySQL's and MariaDB's session as the code expects it, the PHP layer's own (server/game/src/data/db.php MYSQL_MODE):
# strict, every selected column grouped or aggregated, || joining texts and a backslash in a literal a backslash as
# SQLite reads them, a division by zero NULL as SQLite gives it (no ERROR_FOR_DIVISION_BY_ZERO).
MYSQL_SQL_MODE = ("STRICT_ALL_TABLES,ONLY_FULL_GROUP_BY,NO_ZERO_IN_DATE,NO_ZERO_DATE,NO_ENGINE_SUBSTITUTION,"
                  "PIPES_AS_CONCAT,NO_BACKSLASH_ESCAPES")

# The oldest servers OpenDMTQ works with.
OLDEST = {"mysql": (8, 4), "mariadb": (10, 11), "pgsql": (14,)}

# A SQLite database's files: the database, its write-ahead log and the log's shared memory, all of them its size wherever
# a page, the API or the command line tells it (the Server page's data table deletes the same three).
SQLITE_FILES = ("", "-wal", "-shm")


def file_size(path):
    """A SQLite database's size in bytes: its file with the log and the shared memory beside it (SQLITE_FILES), those
    that are there."""
    total = 0
    for suffix in SQLITE_FILES:
        try:
            total += os.path.getsize(path + suffix)
        except OSError:
            pass
    return total

# A pooled connection unused for this long is asked whether it still answers before it is handed out (a server's restart
# or its idle limit may have ended it).
IDLE_CHECK = 30.0

# The databases whose writes this process holds back (a move's last copy and its switch: admin/database_card.py
# hold_writes keeps every other writer out with the write guard, and this process's own writes are refused at once
# rather than after a lock's wait), each by held_key().
_HELD_BACK = set()


def held_key(settings):
    """One database as a hold names it, however its settings were written: SQLite's file by its whole path, a server's
    database by its family (MySQL and MariaDB one), address, port, name and schema."""
    if settings.dialect == "sqlite":
        return ("sqlite", os.path.normcase(os.path.abspath(settings.path or "")))
    family = "pgsql" if settings.dialect == "pgsql" else "mysql"
    return (family, (settings.host or "").lower(), int(settings.port or 0), settings.name or "", settings.schema or "")


def hold_back(settings):
    """This process's writes to the database settings name refused from now on (DbError kind moved), its reads as
    before, until let_go()."""
    _HELD_BACK.add(held_key(settings))


def let_go(settings):
    """This process's writes to the database settings name taken again."""
    _HELD_BACK.discard(held_key(settings))


class DbError(Exception):
    """A statement or a connection that failed. state: SQLSTATE (five characters, "" when the driver gives none); code:
    the driver's number (MySQL's error, SQLite's result code, 0); kind: what became of it (RETRYABLE's note above);
    why: for a connection that failed, what the pages say of it (refused, name, timeout, login, login_cert, no_database,
    no_access, privileges, certificate, tls_needed, no_tls, no_schema, ca, client_cert, client_cert_refused,
    client_cert_needed, driver, other)."""

    # How many there have been in this process: many a read of the pages lets one go and answers with nothing, and whoever keeps what was worked out
    # from reads compares this before and after (the PHP layer's OdqDbError::$count).
    count = 0

    def __init__(self, message, state="", code=0, why=None, kind="other"):
        super().__init__(message)
        DbError.count += 1
        # SQLSTATE, for a log and for the PHP layer's like (OdqDbError->state).
        self.state = state
        # The driver's own number: what the kinds and the insert-if-absent read on MySQL.
        self.code = code
        # What the pages say of a connection that failed (db.why_* in the strings).
        self.why = why
        # What became of it, for write()'s loop, the API's errors and the metrics' error kinds.
        self.kind = kind
        # SQLite's busy that came before its wait ran out (write() sets it): worth another try.
        self.quick = False
        # Failed at the COMMIT itself: whether the database kept the work is unknown, so it never runs again.
        self.at_commit = False

    def retryable(self):
        """True for a failure the whole transaction run again can get past: a deadlock, a lock wait that timed out, a
        serialisation failure, and SQLite's busy that came before its wait ran out (the PHP layer's retryable())."""
        return self.kind in RETRYABLE or (self.kind == "busy" and self.quick)

    @property
    def retry(self):
        """Why running again may help (its kind), else None."""
        return self.kind if self.retryable() else None

    @property
    def reason(self):
        """why, by the PHP layer's name for it (OdqDbError->reason)."""
        return self.why


class Row:
    """A row as sqlite3.Row reads: by place (row[0]), by name without regard to case (row["guid"]), keys(), len(), its
    values in order when iterated, equal to a row with the same names and values."""

    __slots__ = ("_values", "_names", "_index")

    def __init__(self, names, index, values):
        # The names are the cursor's, shared by its rows, as is the index from a lower-case name to a place.
        self._names = names
        self._index = index
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return self._values[self._index[key.lower()]]
            except KeyError:
                raise IndexError("No item with that key") from None
        # A place, or a slice of places (a tuple, as sqlite3.Row gives).
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __eq__(self, other):
        if not isinstance(other, Row):
            return NotImplemented
        return self._names == other._names and self._values == other._values

    def __ne__(self, other):
        equal = self.__eq__(other)
        return equal if equal is NotImplemented else not equal

    def __hash__(self):
        return hash((self._names, self._values))

    def __repr__(self):
        return f"<Row {dict(zip(self._names, self._values))}>"


def plain(value):
    """A value in SQLite's types: a DECIMAL or numeric (SUM, AVG) as an int when it has no fraction, else a float (an
    AVG is a float, as SQLite's); a boolean (PostgreSQL's comparison) as 0 or 1; a memoryview as bytes."""
    kind = type(value)
    if kind is decimal.Decimal:
        return int(value) if value.as_tuple().exponent >= 0 else float(value)
    if kind is bool:
        return int(value)
    if kind is memoryview:
        return bytes(value)
    return value


class Cursor:
    """The rows of one statement on a network database, as a sqlite3 cursor gives them (fetchone, fetchall, fetchmany,
    iteration), each a Row in SQLite's types; rowcount and lastrowid as the layer counts them."""

    def __init__(self, raw, rowcount, lastrowid):
        self._raw = raw
        self.rowcount = rowcount
        self.lastrowid = lastrowid
        # The column names and the index shared by every row of this statement.
        self.description = raw.description if raw is not None else None
        # A statement without rows (an UPDATE) has no description, and no names.
        names = tuple(d[0] for d in self.description) if self.description else ()
        self._names = names
        # Each name in lower case to its place: sqlite3.Row finds a name whatever its case.
        self._index = {}
        for place, name in enumerate(names):
            # The first column of a name wins, as sqlite3.Row's lookup finds it.
            self._index.setdefault(name.lower(), place)

    def _row(self, values):
        return Row(self._names, self._index, tuple(plain(v) for v in values))

    def fetchone(self):
        if self.description is None:
            return None
        values = self._raw.fetchone()
        return None if values is None else self._row(values)

    def fetchmany(self, size=1000):
        if self.description is None:
            return []
        return [self._row(v) for v in self._raw.fetchmany(size)]

    def fetchall(self):
        if self.description is None:
            return []
        return [self._row(v) for v in self._raw.fetchall()]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row


class EmptyCursor:
    """The cursor of a statement that gave nothing to read: an insert-if-absent whose row was there already."""

    description = None
    rowcount = 0
    lastrowid = 0

    def fetchone(self):
        return None

    def fetchmany(self, size=1000):
        return []

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())


def process_zone():
    """The zone this process's local times are in, as an IANA name when the system says one (TZ, /etc/localtime), else
    None; the database's session follows it, so that a day or an hour reads as SQLite's 'localtime' reads it."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if "/" in tz and not tz.startswith("/"):
        return tz
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    marker = "/zoneinfo/"
    return target.split(marker, 1)[1] if marker in target else None


def utc_offset():
    """This process's UTC offset now, as +HH:MM (the session's zone when the server knows no zone by name)."""
    seconds = time.localtime().tm_gmtoff
    sign = "-" if seconds < 0 else "+"
    seconds = abs(seconds)
    return f"{sign}{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def version_tuple(text):
    """A server's version as numbers (8.4.13 -> (8, 4, 13)), from the start of its version text."""
    m = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups() if x is not None) if m else ()


def guard_family(guard):
    """A guard as the metrics name it (their guard label, the PHP layer's alike): its kind without the player's
    or the account's name (player:5 is player, site-user:x is site_user), none for the global guard alone."""
    if not guard:
        return "none"
    return guard.split(":", 1)[0].replace("-", "_")


# ASCII's capitals to small letters, and nothing else (PHP's strtolower(): a name's other letters stay as they are).
ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def guard_lock(guard):
    """The lock a guard takes, as the PHP layer takes it, so that the admin pages and the game exclude each other: its
    ASCII letters in lower case (an account's name is case-free: site-user:Ann is site-user:ann, as SQLite's one lock kept
    both out)."""
    return guard.translate(ASCII_LOWER)


def lock_row(lock):
    """The OdqLock row of a guard's lock on MySQL and MariaDB: its name, or "sha256:" and the hash of one longer than 191
    bytes (OdqLock's key takes 191 characters, and bytes are never fewer than characters), as the PHP layer writes it."""
    raw = lock.encode("utf-8")
    return lock if len(raw) <= 191 else "sha256:" + hashlib.sha256(raw).hexdigest()


_PYMYSQL_PREFERS = []


def pymysql_prefers():
    """True when the installed PyMySQL prefers TLS by itself when given no TLS option (1.2 and later: a context given
    then makes TLS required), False for one that stays plain then (Ubuntu 24.04's 1.0.2, where a context given means
    "when the server offers it"). Told by a connection object made without connecting."""
    if not _PYMYSQL_PREFERS:
        import pymysql
        probe = pymysql.connections.Connection(defer_connect=True)
        _PYMYSQL_PREFERS.append(hasattr(probe, "_ssl_required"))
    return _PYMYSQL_PREFERS[0]


def pg8000_version():
    """pg8000's own version (1.30 and 1.31 take its TLS options differently)."""
    try:
        from importlib import metadata
        return version_tuple(metadata.version("pg8000"))
    except Exception:  # A copy without its metadata: take it for the newer form.
        return (1, 31)


# The TLS alerts a server sends when it refuses the client's certificate: an authority it does not trust, expired, one
# it cannot use or that is revoked, a signature that does not check out.
CLIENT_CERT_ALERTS = ("UNKNOWN_CA", "CERTIFICATE_EXPIRED", "BAD_CERTIFICATE", "CERTIFICATE_UNKNOWN",
                      "CERTIFICATE_REVOKED", "UNSUPPORTED_CERTIFICATE", "DECRYPT_ERROR", "ACCESS_DENIED")


def why_of_tls(error, client_cert=False):
    """What a TLS error means for the pages: the server refused the client's certificate (its alert), asked for one and
    got none (TLS 1.3's certificate_required), or the server's own certificate failed the check. client_cert: a client
    certificate was given, so that TLS ended by the server without its alert (the alert lost to the closed socket: TLS
    1.3 sends it after the client's side of the handshake is done) is that certificate refused."""
    words = f"{getattr(error, 'reason', '') or ''} {error}".upper()
    if "ALERT" in words:
        if "CERTIFICATE_REQUIRED" in words:
            return "client_cert_needed"
        if any(alert in words for alert in CLIENT_CERT_ALERTS):
            return "client_cert_refused"
    if client_cert and not isinstance(error, ssl.SSLCertVerificationError):
        return "client_cert_refused"
    return "certificate"


def socket_error(error):
    """The socket's or TLS's own error under a driver's, through the whole chain of causes (pg8000 wraps a TLS alert in
    a "network error" under a closed connection's): a TLS alert first (it says the most), then a certificate's check,
    any other TLS error, then any other socket error; None when there is none."""
    chain = []
    seen = error
    while seen is not None and len(chain) < 12 and not any(seen is x for x in chain):
        chain.append(seen)
        seen = getattr(seen, "original_exception", None) or seen.__cause__ or seen.__context__
    picks = (lambda x: isinstance(x, ssl.SSLError) and "ALERT" in f"{getattr(x, 'reason', '') or ''} {x}".upper(),
             lambda x: isinstance(x, ssl.SSLCertVerificationError),
             lambda x: isinstance(x, ssl.SSLError),
             lambda x: isinstance(x, OSError))
    for pick in picks:
        for x in chain:
            if pick(x):
                return x
    return None


def why_of_socket(error, client_cert=False):
    """What a failed connection's socket error means for the pages: nothing answered, no such name, no answer in time,
    a certificate this server does not trust, or ours it refused (client_cert: one was given, so that a connection the
    server cut after TLS began is that certificate refused)."""
    if isinstance(error, ssl.SSLCertVerificationError):
        return "certificate"
    if isinstance(error, ssl.SSLError):
        return why_of_tls(error, client_cert)
    if client_cert and isinstance(error, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
        return "client_cert_refused"
    if isinstance(error, socket.gaierror):
        return "name"
    if isinstance(error, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(error, ConnectionRefusedError):
        return "refused"
    if isinstance(error, OSError):
        return "refused"
    return None


def tls_context(mode, ca, cert="", key="", key_password=""):
    """The TLS a connection asks for: for prefer and on, encrypted without the server's certificate checked; for verify,
    checked against ca (else the system's authorities) and the server's name; and, given a client certificate, it with
    its key (an encrypted key with key_password: never a prompt on the console, none given is an empty one). Raises
    DbError (kind connect) before any connection: why ca for an authority's file that cannot be read, client_cert for a
    certificate or key that cannot be used (no PEM certificate, a key that does not match it, a wrong password)."""
    if mode == "verify":
        try:
            ctx = ssl.create_default_context(cafile=ca or None)
        except (OSError, ssl.SSLError, ValueError) as e:
            raise DbError(f"the authority's certificate cannot be read: {e}", why="ca", kind="connect") from e
        ctx.check_hostname = True
    else:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if cert:
        try:
            # OpenSSL asks for an encrypted key's password through this; an unencrypted key never calls it.
            ctx.load_cert_chain(cert, key or None, password=lambda: key_password.encode("utf-8"))
        except (OSError, ssl.SSLError, ValueError) as e:
            raise DbError(f"the client certificate cannot be used: {e}", why="client_cert", kind="connect") from e
    return ctx


class Database:
    """One connection to the server's database, and what the code does with it (the module's docstring)."""

    # A function the metrics hang here (metrics.py): called with an event's name and its fields for every statement
    # (query), retry, error, connection and transaction. None costs nothing.
    observer = None

    def __init__(self, settings, role, timed, schema):
        self.settings = settings
        # Who this is to the server (application_name, program_name), and whether a request's time limit applies.
        self.role = role
        self.timed = timed
        self.schema = schema
        self.dialect = settings.dialect
        # The server's version text, and as numbers (SQLite: the library's).
        self.server_version = ""
        self.version = ()
        self.raw = None
        # The depth of the open transaction (0: autocommit), and whether its COMMIT raises the change number.
        self._depth = 0
        self._stamp_due = False
        # SQLite's changes() and last_insert_rowid() as the layer counts them, for the last statement.
        self._changes = 0
        self._insert_id = 0
        # Each text rendered once (statements are constants, or made of constants).
        self._rendered = {}
        # A soft statement's savepoints are numbered within the transaction.
        self._savepoints = 0
        # When the connection was last used (the pool's check of an idle one).
        self.used_at = time.monotonic()
        # The retries this handle's transactions needed (for the tests and the metrics).
        self.retries = 0
        # PostgreSQL: the TLS options pg8000 takes, by its version.
        self._pg8000 = None
        # A connection whose statement failed for the connection's sake: the pool closes it instead of keeping it.
        self.broken = False
        # The error that broke the open transaction, if one did: on PostgreSQL any failed statement (it then commits
        # nothing), on MySQL and MariaDB a deadlock (InnoDB rolled the whole transaction back and freed its locks, and what
        # came after would run outside any transaction). Nothing more runs in it, and its COMMIT raises that error instead
        # (a deadlock's: write() runs the work again), however the work caught it.
        self._broken = None
        # The guards' locks the open transaction holds (each taken once).
        self._guards = set()
        # MySQL's step between the ids it hands out (auto_increment_increment), read at the first INSERT of several rows.
        self._id_step = None
        # True for the connection that holds a database's writes back (hold_back): the one writer never refused there.
        self.holds = False

    # ------------------------------------------------------------------------------------------------ connecting

    @classmethod
    def connect(cls, settings, role="admin", timed=None, schema=None, create=False):
        """A handle on settings' database. role names it to the server (opendmtq-<role>); timed: whether a statement's
        time limit applies (a request's: the admin pages; not a tool's: a move, a backup), by default for the admin role
        only. schema: the schema (the change number's slots, INSERT OR REPLACE's keys), loaded when not given. create
        (SQLite): make the file when it is not there (a snapshot), else an existing file only, as the admin pages open
        it today (a database away must not leave an empty one in its place)."""
        if timed is None:
            timed = role == "admin"
        # A statement_timeout of 0 is none (the settings' own way of saying a tool's).
        timed = timed and settings.statement_timeout > 0
        db = cls(settings, role, timed, schema)
        started = time.perf_counter()
        if settings.dialect == "sqlite":
            db._open_sqlite(create)
        elif settings.dialect in ("mysql", "mariadb"):
            db._open_mysql()
        else:
            db._open_pgsql()
        db._observe("connect", ms=(time.perf_counter() - started) * 1000)
        return db

    def _open_sqlite(self, create):
        """SQLite's file, as the admin pages open it today: five seconds' wait for another writer, rows as sqlite3.Row,
        texts read leniently (a name an older server stored with bytes that are no UTF-8 reads with U+FFFD for them)."""
        path = self.settings.path
        mode = "rwc" if create else "rw"
        try:
            con = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode={mode}", uri=True,
                                  timeout=self.settings.lock_timeout, isolation_level=None, check_same_thread=False)
        except sqlite3.Error as e:
            raise self._error(e) from e
        con.row_factory = sqlite3.Row
        con.text_factory = lambda raw: raw.decode("utf-8", "replace")
        self.raw = con
        self.server_version = sqlite3.sqlite_version
        self.version = version_tuple(self.server_version)

    def _open_mysql(self):
        """MySQL or MariaDB through PyMySQL: autocommit (the layer opens each transaction), matched rows counted for an
        UPDATE as SQLite counts them (FOUND_ROWS), utf8mb4 with the binary collation, then the session as the code
        expects it."""
        try:
            import pymysql
            from pymysql.constants import CLIENT
        except ImportError as e:
            raise DbError("PyMySQL is not installed", why="driver", kind="connect") from e
        s = self.settings
        # The connect's time limit covers the server's greeting and the sign-in too (PyMySQL's connect_timeout covers the
        # TCP connection alone: a listener that says nothing, a service of another kind, held a tool's connect for good).
        options = dict(host=s.host, port=s.port, user=s.user, password=s.password, database=s.name, charset="utf8mb4",
                       autocommit=True, client_flag=CLIENT.FOUND_ROWS, connect_timeout=max(1, s.connect_timeout),
                       read_timeout=max(1, s.connect_timeout), write_timeout=max(1, s.connect_timeout),
                       program_name=f"opendmtq-{self.role}")
        if s.tls == "off":
            options["ssl_disabled"] = True
        elif s.tls == "prefer" and pymysql_prefers() and not s.cert:
            # PyMySQL 1.2's own default is prefer (encrypted when the server offers it, unchecked, else plain), and a
            # context given to it means "TLS or nothing" there (MariaDB 10.11 offers none: 2026).
            pass
        else:
            # PyMySQL 1.0's context: TLS when the server offers it, else plain (on, verify and a client certificate are
            # checked below). A client certificate makes prefer on: a server that asks for one takes no plain sign-in.
            options["ssl"] = tls_context(s.tls, s.ca, s.cert, s.key, s.key_password)
        # Made first and connected after, so that a refusal can still be read beside what the server offered (its
        # greeting's capabilities: whether it speaks TLS at all).
        con = pymysql.connections.Connection(defer_connect=True, **options)
        try:
            con.connect()
        except Exception as e:  # PyMySQL's errors, a socket's, a TLS handshake's, and its RuntimeError for RSA.
            error = self._connect_error(e)
            if error.code == 1045 and not s.cert:
                # MySQL and MariaDB say only 1045 for a wrong password, and for an account that takes encrypted
                # connections only or a client certificate only: told apart as far as the server lets anyone.
                error.why = self._why_refused(con, options, CLIENT)
            raise error from e
        self.raw = con
        # Connected: a request's statement never waits on the socket longer than its own limits allow, a tool's as long
        # as it takes (PyMySQL reads these at each read and write).
        wait = s.statement_timeout + s.lock_timeout + 10 if self.timed else None
        con._read_timeout = con._write_timeout = wait
        try:
            self.server_version = con.get_server_info()
            self.dialect = "mariadb" if "mariadb" in self.server_version.lower() else (
                "mariadb" if s.dialect == "mariadb" else "mysql")
            # MariaDB's 5.5.5- prefix (an old client's workaround) is no part of its version.
            self.version = version_tuple(self.server_version.split("5.5.5-", 1)[-1])
            cur = con.cursor()
            if s.tls in ("on", "verify") or s.cert:
                cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
                cipher = cur.fetchone()
                if not cipher or not cipher[1]:
                    raise DbError("the server offers no encryption", why="no_tls", kind="connect")
            collation = sql_module.BINARY_COLLATION[self.dialect]
            wait = max(1, int(round(s.lock_timeout)))
            for statement in (f"SET NAMES utf8mb4 COLLATE {collation}",
                              "SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED",
                              f"SET SESSION sql_mode = '{MYSQL_SQL_MODE}'",
                              # A row's lock and a table's (another's schema change) waited for alike.
                              f"SET SESSION innodb_lock_wait_timeout = {wait}",
                              f"SET SESSION lock_wait_timeout = {wait}"):
                cur.execute(statement)
            if self.timed:
                if self.dialect == "mariadb":
                    cur.execute(f"SET SESSION max_statement_time = {s.statement_timeout:g}")
                else:
                    cur.execute(f"SET SESSION max_execution_time = {int(s.statement_timeout * 1000)}")
            self._mysql_zone(cur)
            cur.close()
        except DbError:
            con.close()
            raise
        except Exception as e:  # The session's statements on a server that refuses one: no connection made.
            con.close()
            raise self._connect_error(e) from e

    def _why_refused(self, con, options, client):
        """Why MySQL or MariaDB refused a sign-in made with no client certificate (1045, which the server says alike for a
        wrong password, an account that takes encrypted connections only and one that takes a client certificate only),
        as far as the server lets anyone tell. con: the refused connection (its greeting read); options: its PyMySQL
        options; client: PyMySQL's CLIENT flags. Over TLS: the user or the password, or a client certificate (login_cert).
        Without TLS on a server that offers it: the same sign-in once more over TLS, its certificate not checked; taken
        there, the account takes encrypted connections only (tls_needed), refused there too, login_cert. A server that
        offers no TLS: the user or the password (login)."""
        import pymysql
        # The server's greeting says whether it speaks TLS at all (none read: a refusal before it, said as it was).
        offered = bool((getattr(con, "server_capabilities", 0) or 0) & client.SSL)
        if not offered:
            return "login"
        if self.settings.tls != "off":
            # prefer, on and verify went over TLS (PyMySQL 1.2's own prefer, a context with 1.0): the server's 1045 there
            # is the password's, or a client certificate's that was not given.
            return "login_cert"
        # Encryption off: the same account, once over TLS, the server's certificate not checked (what it says of the
        # account is all that is asked here; nothing is read or written).
        again = {k: v for k, v in options.items() if k != "ssl_disabled"}
        again["ssl"] = tls_context("on", "")
        try:
            pymysql.connect(**again).close()
        except pymysql.err.MySQLError as e:
            # Refused over TLS too: the password, or a client certificate only.
            return "login_cert" if e.args and e.args[0] == 1045 else "login"
        except Exception:  # noqa: BLE001 - a socket's or a handshake's error on the second try: the first's reason stands
            return "login"
        return "tls_needed"

    def _mysql_zone(self, cur):
        """The session's zone, the process's: by its name when the server knows zones by name, else its offset now."""
        import pymysql
        zone = process_zone()
        if zone:
            try:
                cur.execute("SET time_zone = %s", (zone,))
                return
            except pymysql.err.MySQLError:
                pass
        cur.execute("SET time_zone = %s", (utc_offset(),))

    def _open_pgsql(self):
        """PostgreSQL through pg8000: autocommit (the layer opens each transaction), the lock and statement limits, the
        process's zone, the search path when the settings name a schema."""
        try:
            import pg8000.dbapi
        except ImportError as e:
            raise DbError("pg8000 is not installed", why="driver", kind="connect") from e
        s = self.settings
        self._pg8000 = pg8000_version()
        newer = self._pg8000 >= (1, 31)

        def attempt(tls):
            return pg8000.dbapi.connect(user=s.user, host=s.host, port=s.port, database=s.name, password=s.password,
                                        ssl_context=tls, timeout=max(1, s.connect_timeout),
                                        application_name=f"opendmtq-{self.role}")

        try:
            if s.tls == "off":
                # 1.31 says "no TLS" with False, 1.30 with None.
                con = attempt(False if newer else None)
            elif s.tls == "prefer" and newer and not s.cert:
                # 1.31's None: encrypted when the server offers it, unchecked, else plain (libpq's sslmode=prefer).
                con = attempt(None)
            elif s.tls == "prefer" and not s.cert:
                try:
                    con = attempt(tls_context("on", ""))
                except pg8000.dbapi.InterfaceError as e:
                    if "refuses SSL" not in str(e):
                        raise
                    con = attempt(None)
            else:
                # on, verify, and a client certificate (prefer is on with one): TLS or no connection.
                con = attempt(tls_context(s.tls, s.ca, s.cert, s.key, s.key_password))
        except Exception as e:  # pg8000's errors, a socket's, a TLS handshake's.
            raise self._connect_error(e) from e
        self.raw = con
        try:
            con.autocommit = True
            # The socket waits as long as a statement may take: a tool's not at all, a request's its own limits.
            sock = getattr(con, "_usock", None)
            if sock is not None:
                sock.settimeout(s.statement_timeout + s.lock_timeout + 10 if self.timed else None)
            cur = con.cursor()
            cur.execute("SHOW server_version")
            self.server_version = cur.fetchone()[0]
            self.version = version_tuple(self.server_version)
            # READ COMMITTED said, not assumed (a server's own default may be another).
            cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute(f"SET lock_timeout = '{int(s.lock_timeout * 1000)}ms'")
            cur.execute(f"SET statement_timeout = '{int(s.statement_timeout * 1000) if self.timed else 0}ms'")
            cur.execute("SET client_encoding = 'UTF8'")
            # SET takes no parameter: set_config() does the same with one.
            zone = process_zone()
            if zone:
                cur.execute("SELECT set_config('TimeZone', %s, false)", (zone,))
            else:
                cur.execute(f"SET TIME ZONE INTERVAL '{utc_offset()}' HOUR TO MINUTE")
            if s.schema:
                cur.execute("SELECT set_config('search_path', %s, false)", (s.schema,))
                # A schema the path skipped (not there, or not the account's to use): PostgreSQL would quietly make and
                # read the tables of the next one in the path, or of none.
                cur.execute("SELECT current_schema()")
                if cur.fetchone()[0] != s.schema:
                    raise DbError(f"there is no schema {s.schema} this account may use", state="3F000",
                                  why="no_schema", kind="connect")
        except DbError:
            con.close()
            raise
        except Exception as e:  # The session's statements on a server that refuses one: no connection made.
            con.close()
            raise self._connect_error(e) from e

    def close(self):
        """The connection closed (a transaction left open rolled back by the server)."""
        if self.raw is not None:
            try:
                self.raw.close()
            except Exception:  # A connection that is gone already: nothing to close.
                pass
            self.raw = None

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.close()
        return False

    # ------------------------------------------------------------------------------------------------ errors

    def _connect_error(self, e):
        """A connection that could not be made (kind connect), with what the pages say of it (why: other when nothing
        says more), as the PHP layer reports one."""
        if isinstance(e, DbError):
            error = e
        elif isinstance(e, RuntimeError) and "cryptography" in str(e):
            # MySQL 8.4's sign-in over plain TCP, the server's cache cold: RSA, which needs a library this install has
            # not; over TLS the password goes inside TLS.
            error = DbError(str(e), why="tls_needed")
        elif isinstance(e, ssl.SSLError):
            error = DbError(str(e), why=why_of_tls(e))
        else:
            error = self._error(e)
            if error.why is None:
                # The socket's error under the driver's own, or the socket's own (a read that timed out).
                error.why = (why_of_socket(socket_error(e), bool(self.settings.cert))
                             or ("refused" if error.code in (2002, 2003) else None))
            if error.why is None and error.kind == "gone" and self.settings.cert:
                # The server ended the connection after TLS began and its alert never came (a clean end of the stream:
                # Windows' sockets give no error for it): with a client certificate given, that certificate refused.
                error.why = "client_cert_refused"
        # Whatever the driver called it (a greeting cut short is "gone" to it), no connection came of it.
        error.kind = "connect"
        error.why = error.why or "other"
        return error

    def _error(self, e):
        """The driver's error as a DbError: SQLSTATE, the driver's number, and its kind (RETRYABLE's note)."""
        if isinstance(e, DbError):
            return e
        if isinstance(e, sqlite3.Error):
            code = getattr(e, "sqlite_errorcode", None)
            text = str(e)
            if code is None:
                # Python before 3.11 names no code: the words say which.
                code = 5 if "database is locked" in text else 6 if "table is locked" in text else 0
            primary = code & 0xFF
            # Another writer held the file (busy, locked), a constraint, a file this process may not write (8).
            kind = ("busy" if primary in SQLITE_BUSY else "constraint" if isinstance(e, sqlite3.IntegrityError)
                    else "read_only" if primary == 8 else "other")
            why = "no_database" if "unable to open" in text else None
            return DbError(text, state="", code=code, why=why, kind=kind)
        module = type(e).__module__ or ""
        if module.startswith("pymysql"):
            code = e.args[0] if e.args and isinstance(e.args[0], int) else 0
            text = e.args[1] if len(e.args) > 1 else str(e)
            # 1044: an account with no right on that database, which MySQL and MariaDB also say of a database that is not
            # there (no_access: either; 1049 is said only to an account that may see every database).
            why = {1045: "login", 1049: "no_database", 3159: "tls_needed", 1044: "no_access"}.get(code)
            if code == 2026:
                # PyMySQL 1.2's TLS asked for: the server offers none, or its handshake failed (a certificate refused).
                why = "no_tls" if "support" in str(text) else "certificate"
            if code in (2002, 2003):
                why = why_of_socket(socket_error(e)) or "refused"
            # The connection gone (MYSQL_GONE, or PyMySQL's own InterfaceError on a socket closed already) is the
            # connection's, not the statement's.
            gone = code in MYSQL_GONE or type(e).__name__ == "InterfaceError"
            # A constraint: PyMySQL's IntegrityError (a duplicate key, a NULL in a NOT NULL column, a foreign key), and
            # MariaDB's CHECK (4025, SQLSTATE 23000 as the others).
            constraint = type(e).__name__ == "IntegrityError" or code in (1062, 4025)
            kind = MYSQL_KINDS.get(code) or ("gone" if gone else "constraint" if constraint else "other")
            return DbError(str(text), state=MYSQL_STATES.get(code, "23000" if constraint else "HY000"), code=code,
                           why=why, kind=kind)
        if module.startswith("pg8000"):
            fields = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
            state = fields.get("C", "")
            text = fields.get("M", str(e))
            why = {"28P01": "login", "28000": "login", "3D000": "no_database", "42501": "privileges"}.get(state)
            if state == "28000":
                # The sign-in refused by pg_hba's rule: a client certificate it asks for and did not get, or one that
                # names another account; a rule that takes encrypted connections only.
                m = str(text).lower()
                why = ("client_cert_needed" if "requires a valid client certificate" in m else
                       "client_cert_refused" if "certificate authentication failed" in m else
                       "tls_needed" if "no encryption" in m else "login")
            # The connection's end: class 08, and a server shutting down or restarting (PG_GONE).
            kind = PG_KINDS.get(state) or ("constraint" if state.startswith("23")
                                           else "gone" if state[:2] == "08" or state in PG_GONE else "other")
            if not state:
                # pg8000's own error: the connection's when a socket failed or the server refused TLS, else the
                # statement's (a parameter it could not send).
                cause = e.__cause__ or e.__context__
                words = str(e).lower()
                network = isinstance(cause, OSError) or any(w in words for w in (
                    "network error", "communication error", "can't create a connection", "refuses ssl", "closed",
                    "timed out", "timeout"))
                kind = "gone" if network else "other"
                why = (("no_tls" if "refuses ssl" in words else why_of_socket(socket_error(e), bool(self.settings.cert)))
                       if network else None)
            return DbError(str(text), state=state, code=0, why=why, kind=kind)
        return DbError(str(e), kind="other")

    def _observe(self, event, **fields):
        """Tells the metrics (Database.observer) of an event; never fails the statement."""
        if Database.observer is not None:
            try:
                Database.observer(event, dialect=self.dialect, role=self.role, **fields)
            except Exception:  # The metrics' trouble is never the data's.
                pass

    # ------------------------------------------------------------------------------------------------ statements

    def q(self, name):
        """A name quoted for this dialect, for the few statements that name tables from a list."""
        return schema_module.quote(name, self.dialect)

    def sql(self, text):
        """The statement as this dialect runs it (sql.render; SQLite's text as it is). Raises DbError (kind refused)
        for a form the dialect has none of."""
        if self.dialect == "sqlite":
            return text
        rendered = self._rendered.get(text)
        if rendered is None:
            try:
                rendered = sql_module.render(text, self.dialect, self._schema())
            except sql_module.Refused as e:
                raise DbError(str(e), state="HY000", code=0, kind="refused") from e
            self._rendered[text] = rendered
        return rendered

    def _schema(self):
        """The schema (loaded at first need: the change number's slots, INSERT OR REPLACE's keys)."""
        if self.schema is None:
            try:
                self.schema = schema_module.Schema.load()
            except (OSError, ValueError):
                return None
        return self.schema

    def params(self, text, params):
        """The rendered statement and its parameters in the driver's form: ? and :name as %s with the values in their
        order (a name used twice gives its value twice), and a literal % doubled where the driver formats (PyMySQL: the
        whole text; pg8000: outside quotes). A float on PostgreSQL goes in as a double (pg8000 sends its text, which
        PostgreSQL would take as the type of the column it meets: a whole number's column then refused 100.5), as SQLite
        and PyMySQL bind one. A statement without parameters goes as it is."""
        named = isinstance(params, dict)
        if not params:
            return text, None
        out, values = [], []

        def placeholder(value):
            # A finite float on PostgreSQL typed as a double; anything else as the driver binds it.
            if self.dialect == "pgsql" and isinstance(value, float) and math.isfinite(value):
                return "CAST(%s AS DOUBLE PRECISION)"
            return "%s"
        # ? takes the next value; ?N (SQLite's numbered form) the Nth.
        following = 0
        for kind, tok in sql_module.tokens(text):
            if kind == sql_module.PARAM and tok[0] == "?" and not named:
                place = int(tok[1:]) - 1 if len(tok) > 1 else following
                following = place + 1
                if not 0 <= place < len(params):
                    raise DbError(f"no value for {tok}: {len(params)} given", kind="other")
                values.append(params[place])
                out.append(placeholder(params[place]))
            elif kind == sql_module.PARAM and tok[0] == ":" and named:
                key = tok[1:]
                if key not in params:
                    raise DbError(f"no value for :{key}", kind="other")
                values.append(params[key])
                out.append(placeholder(params[key]))
            elif "%" in tok and (self.dialect != "pgsql" or not (kind in (sql_module.STR, sql_module.QID) or
                                                                  (kind == sql_module.CMT and tok.startswith("--")))):
                # PyMySQL formats the whole text with %; pg8000 reads quotes and line comments as they are.
                out.append(tok.replace("%", "%%"))
            else:
                out.append(tok)
        if not named and following != len(params) and all(len(t) == 1 for k, t in sql_module.tokens(text)
                                                           if k == sql_module.PARAM):
            raise DbError(f"{following} ? for {len(params)} values", kind="other")
        return "".join(out), values

    def execute(self, text, params=(), native=False):
        """Runs a statement and gives its cursor. A write outside a transaction on a network database is a transaction
        of its own under the global guard (a restore or a move waits for it, and it for them); any statement outside a
        transaction that lost a deadlock or a lock wait had no effect and runs again. native: the text is the dialect's
        own already (native())."""
        if _HELD_BACK and sql_module.is_write(text):
            self._refuse_held()
        if self.dialect != "sqlite" and self._depth == 0 and sql_module.is_write(text):
            return self.write("", lambda tx: tx._run(text, params, native))
        if self._depth > 0:
            return self._run(text, params, native)
        for attempt in range(1, TRIES + 1):
            try:
                return self._run(text, params, native)
            except DbError as e:
                # A read on a connection the server ended (its restart, its idle limit): a new connection, once, and
                # the read again (it changed nothing, so nothing can happen twice).
                if e.kind == "gone" and attempt == 1 and self.dialect != "sqlite":
                    self._reopen()
                    continue
                if not e.retryable() or attempt >= TRIES:
                    raise
                self._retried(e, attempt)

    def _refuse_held(self):
        """A write to a database whose writes this process holds back (hold_back), refused at once: nothing written
        there after a move's last copy would reach the database the server starts on."""
        if not self.holds and held_key(self.settings) in _HELD_BACK:
            raise DbError("the server's data is moving to another database: nothing is written here meanwhile",
                          kind="moved")

    def _reopen(self):
        """The connection made again with the same settings, after the server ended the one before."""
        try:
            self.raw.close()
        except Exception:  # Gone already: nothing to close.
            pass
        self.raw = None
        # Broken until the new one is made: a pool never keeps a handle without a connection.
        self.broken = True
        if self.dialect in ("mysql", "mariadb"):
            self._open_mysql()
        else:
            self._open_pgsql()
        self.broken = False

    def executemany(self, text, rows):
        """Runs a statement once for each of rows (inserts in batches: PyMySQL makes one statement of many rows;
        PostgreSQL's driver sends them one by one), in one transaction on a network database outside one."""
        rows = list(rows)
        if _HELD_BACK:
            self._refuse_held()
        if self.dialect == "sqlite":
            return self._sqlite_many(text, rows)
        if self._depth == 0:
            return self.write("", lambda tx: tx.executemany(text, rows))
        # Inside the transaction: each row its statement, the changes their sum, as sqlite3's executemany counts them.
        total = 0
        for row in rows:
            cur = self._run(text, row)
            total += max(0, cur.rowcount)
        self._changes = total
        # Nothing to read: a cursor of the counts alone.
        return Cursor(None, total, self._insert_id)

    def _sqlite_many(self, text, rows):
        """executemany on SQLite: sqlite3's own, its changes the rows' total."""
        try:
            cur = self.raw.executemany(text, rows)
        except sqlite3.Error as e:
            raise self._error(e) from e
        self._changes = max(0, cur.rowcount)
        return cur

    def rows(self, text, params=()):
        """Every row of a statement."""
        return self.execute(text, params).fetchall()

    def row(self, text, params=()):
        """The first row of a statement, or None."""
        return self.execute(text, params).fetchone()

    def value(self, text, params=(), default=None):
        """The first value of the first row, or default when there is none."""
        r = self.row(text, params)
        return default if r is None else r[0]

    def changes(self):
        """The rows the last statement that changed data changed, counted as SQLite counts them (an upsert's update is
        one, an ignored row none)."""
        return self._changes

    def insert_id(self):
        """The id the last INSERT made (SQLite's last_insert_rowid()), 0 for none."""
        return self._insert_id

    @property
    def in_transaction(self):
        """True while a write transaction is open."""
        return self._depth > 0

    def _broken_error(self):
        """The error of a transaction a statement broke, for its next statement and its COMMIT: a deadlock's own (the
        work runs again), else lost (the database keeps none of it), as the PHP layer says it."""
        if self._broken.retryable():
            return self._broken
        error = DbError("a statement of the transaction failed, so the database keeps none of it", state="25P02",
                        kind="lost")
        error.__cause__ = self._broken
        return error

    def _run(self, text, params, native=False):
        """One statement, once: rendered, run, its rows' count and id kept, its change number noted. In a transaction a
        statement broke, nothing runs: the work hears of it at once (and the COMMIT again: _commit)."""
        if self._depth > 0 and self._broken is not None:
            raise self._broken_error()
        self.used_at = time.monotonic()
        started = time.perf_counter()
        try:
            if self.dialect == "sqlite":
                cur = self._run_sqlite(text, params)
            else:
                cur = self._run_network(text, params, native)
        except DbError as e:
            # A transaction this statement broke: PostgreSQL's by any failure (it aborts the whole transaction, and its
            # COMMIT would keep nothing and say nothing), MySQL's and MariaDB's by a deadlock (InnoDB rolled all of it
            # back).
            if self._depth > 0 and (self.dialect == "pgsql" or (self.dialect != "sqlite" and e.kind == "deadlock")):
                self._broken = e
            self._observe("error", kind=e.kind, reason=e.why)
            raise
        self._observe("query", kind="write" if sql_module.is_write(text) else "read",
                      ms=(time.perf_counter() - started) * 1000)
        return cur

    def _run_sqlite(self, text, params):
        """On SQLite: the code's text as it is, through sqlite3 (BoardStamp's triggers raise the change number)."""
        try:
            cur = self.raw.execute(text, params)
        except sqlite3.Error as e:
            raise self._error(e) from e
        # changes() counts the last statement that changed data, as SQLite's does: a SELECT leaves it.
        verb = sql_module.verb(text)[0]
        if verb in WRITE_VERBS:
            count = cur.rowcount
            if count < 0:
                # sqlite3 counts a statement whose first word is its verb only (not one after a WITH, nor before Python
                # 3.11 one after a comment): SQLite's own count then.
                count = self.raw.execute("SELECT changes()").fetchone()[0]
            self._changes = max(0, count)
            if verb in ("INSERT", "REPLACE"):
                # The connection's last rowid, as SQLite's last_insert_rowid() gives it: an insert that put no row in (a
                # duplicate ignored) leaves the one before.
                self._insert_id = cur.lastrowid or self._insert_id
        return cur

    def _run_network(self, text, params, native=False):
        """On MySQL, MariaDB and PostgreSQL: rendered (unless native), the parameters converted, an insert-if-absent's
        duplicate taken as SQLite takes it, the counts as SQLite gives them."""
        rendered = text if native else self.sql(text)
        # The marks stand right after the statement's last word: before any whitespace or ";" that ends it.
        body = rendered.rstrip(sql_module.SPACES + ";")
        ignore_one = body.endswith(sql_module.IGNORE_ONE)
        ignore_many = body.endswith(sql_module.IGNORE_MANY)
        if ignore_one or ignore_many:
            # The mark is the layer's to read, not the server's: it goes before the statement does.
            mark = sql_module.IGNORE_MANY if ignore_many else sql_module.IGNORE_ONE
            at = rendered.rfind(mark)
            rendered = rendered[:at] + rendered[at + len(mark):]
        # The verb past comments and a WITH (REPLACE for MySQL's INSERT OR REPLACE).
        verb = sql_module.verb(rendered)[0]
        insert = verb in ("INSERT", "REPLACE")
        returning = None
        if self.dialect == "pgsql" and insert and not RETURNING.search(rendered):
            # The id the INSERT made, as SQLite's last_insert_rowid() gives it: the table's own id or row number, and
            # whether each row was inserted (an upsert's updated row is no new one: SQLite keeps the id then). lastval()
            # would abort a transaction where no id was drawn. Added before the statement's closing ";", and read only
            # where the layer added it (a statement's own RETURNING gives its rows to the caller).
            returning = self._id_column(sql_module.changed_table(text))
            if returning:
                rendered = (re.sub(r"\s*;\s*$", "", rendered) + "\nRETURNING " + schema_module.quote(returning, "pgsql")
                            + ", (xmax = 0) AS odq_inserted")
        statement, values = self.params(rendered, params)
        raw = self.raw.cursor()
        if ignore_many:
            # INSERT IGNORE skips a duplicate with a warning and also a row it had to change: the statement in a
            # savepoint, and any warning but a duplicate's puts its rows back and fails it.
            self._execute_raw(raw, "SAVEPOINT odq_ignore", None)
        try:
            self._execute_raw(raw, statement, values)
        except DbError as e:
            if ignore_one and e.code == 1062:
                # The row was there: ignored, none changed, as SQLite's INSERT OR IGNORE counts it (the last id kept).
                self._changes = 0
                return EmptyCursor()
            if ignore_many:
                self._raw("ROLLBACK TO SAVEPOINT odq_ignore")
            raise
        # The statement's own count, before the layer's next statements on another cursor.
        count = raw.rowcount if raw.rowcount is not None else -1
        if ignore_many:
            other = [w for w in self._raw("SHOW WARNINGS").fetchall() if int(w[1]) != 1062]
            if other:
                self._raw("ROLLBACK TO SAVEPOINT odq_ignore")
                raise DbError(f"an insert-if-absent's row was refused: {other[0][1]} {other[0][2]}", state="23000",
                              code=int(other[0][1]), kind="constraint")
            self._raw("RELEASE SAVEPOINT odq_ignore")
        if verb in WRITE_VERBS:
            # The rows of an INSERT's VALUES (None for one of a SELECT).
            rows = sql_module.values_rows(rendered) if insert else None
            # MySQL counts an upsert's updated row and a REPLACE of a row there as two, SQLite every row it inserted or
            # updated as one: of VALUES, the rows given (an INSERT ... SELECT's count stays MySQL's).
            if (self.dialect != "pgsql" and count > 0 and rows is not None and
                    (verb == "REPLACE" or "ON DUPLICATE KEY UPDATE" in rendered.upper())):
                count = rows
            self._changes = max(0, count)
            if insert:
                self._insert_id = self._made_id(raw, returning, rows)
            # A change of the boards' tables (the schema's "stamp" ones) raises the change number at the COMMIT.
            if self._changes > 0 and self._stamped(text):
                self._stamp_due = True
        if returning:
            # The INSERT's rows were its ids: read, nothing more to give.
            return Cursor(None, count, self._insert_id)
        return Cursor(raw, count, self._insert_id)

    def _id_column(self, table_name):
        """The column that holds the id an INSERT into table_name makes on PostgreSQL: its auto id, else its row number,
        else None."""
        schema = self._schema()
        table = schema.table(table_name) if schema is not None and table_name else None
        if table is None:
            return None
        auto = table.auto()
        if auto is not None:
            return auto.name
        return "rowid" if table.has_rowid_column("pgsql") else None

    def _made_id(self, raw, returning, rows=None):
        """The id the INSERT just run made, else the last one kept (as SQLite's last_insert_rowid() keeps it): MySQL's
        insert id (an explicit one too) when the INSERT changed a row, PostgreSQL's last inserted row by RETURNING.
        rows: the rows of its VALUES."""
        if self.dialect == "pgsql":
            if not returning:
                return self._insert_id
            made = [r[0] for r in raw.fetchall() if r[1] is True or r[1] == 1]
            return int(made[-1]) if made else self._insert_id
        made = int(raw.lastrowid or 0)
        if made > 0 and rows is not None and rows > 1 and self._changes == rows:
            # MySQL names the first of several rows a statement of VALUES inserted, SQLite the last: their ids follow
            # each other by the server's step (InnoDB hands a statement's out together; replication may set a step of
            # more than 1), read the first time it is needed, as the PHP layer reads them.
            if self._id_step is None:
                step = self._raw("SELECT @@auto_increment_increment").fetchone()[0]
                self._id_step = max(1, int(step or 1))
            made += (rows - 1) * self._id_step
        return made if made > 0 and self._changes > 0 else self._insert_id

    def _stamped(self, text):
        """True when the statement changes a table the boards are made of (PlayLog, Play, Member: the schema's "stamp"
        tables), by the table it names as the PHP layer reads it (sql.changed_table)."""
        table = sql_module.changed_table(text)
        if table is None:
            return False
        schema = self._schema()
        if schema is None or schema.table(table) is None:
            return table in ("PlayLog", "Play", "Member")
        return schema.table(table).stamp

    def _execute_raw(self, raw, statement, values):
        """The driver's execute, its error as a DbError (a connection that failed marked, so that the pool drops it)."""
        try:
            if values is None:
                raw.execute(statement)
            else:
                raw.execute(statement, values)
        except Exception as e:  # The driver's errors, whatever their class.
            error = self._error(e)
            if error.kind in ("gone", "connect"):
                self.broken = True
            raise error from e

    def _raw(self, statement, values=None):
        """A statement of the layer's own (guards, savepoints, the change number), in the driver's form already."""
        raw = self.raw.cursor()
        self._execute_raw(raw, statement, values)
        return raw

    # ------------------------------------------------------------------------------------------------ transactions

    def _begin(self, guard):
        """Opens the write transaction for guard: SQLite's whole file; elsewhere the global guard (shared, or alone for
        a restore) and the guard's own lock, each held until COMMIT or ROLLBACK whatever happens to the request."""
        if _HELD_BACK:
            self._refuse_held()
        alone = guard == "restore"
        self._broken = None
        self._guards = set()
        if self.dialect == "sqlite":
            # The database's write lock at once (a deferred BEGIN could fail at its first write, past the busy wait).
            self._raw_sqlite("BEGIN IMMEDIATE")
        elif self.dialect == "pgsql":
            self._raw("BEGIN")
            self._raw("SELECT pg_advisory_xact_lock(hashtextextended('opendmtq:global', 0))" if alone else
                      "SELECT pg_advisory_xact_lock_shared(hashtextextended('opendmtq:global', 0))")
        else:
            self._raw("START TRANSACTION")
            self._raw("SELECT name FROM OdqLock WHERE name = 'global' " + ("FOR UPDATE" if alone else "LOCK IN SHARE MODE"))
        self._depth = 1
        self._stamp_due = False
        self._savepoints = 0
        # A restore holds the global guard alone and needs no other.
        if not alone:
            self._take_guard(guard)

    def _take_guard(self, guard):
        """A guard's own lock, held to the end of the transaction, taken once in it ("" and SQLite take none): on
        PostgreSQL an advisory lock, on MySQL and MariaDB OdqLock's row, by the name the PHP layer locks."""
        lock = guard_lock(guard)
        if not lock or self.dialect == "sqlite" or lock in self._guards:
            return
        if self.dialect == "pgsql":
            self._raw("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ["opendmtq:" + lock])
        else:
            # The row's lock is taken by the upsert itself (an exclusive lock on the key, made where it is missing).
            self._raw("INSERT INTO OdqLock (name) VALUES (%s) ON DUPLICATE KEY UPDATE name = name", [lock_row(lock)])
        self._guards.add(lock)

    def _join(self, guard):
        """A write inside an open transaction: its guard taken too (network databases), the outer transaction's COMMIT
        its own."""
        if guard != "restore":
            self._take_guard(guard)

    def _raw_sqlite(self, statement):
        """A statement of the layer's own on SQLite."""
        try:
            self.raw.execute(statement)
        except sqlite3.Error as e:
            raise self._error(e) from e

    def _commit(self):
        """The change number raised (one of its rows, at random) when the transaction changed the boards' tables, then
        COMMIT. On PostgreSQL a transaction one of whose statements failed (outside soft()) is refused instead: its
        COMMIT would answer as if it kept everything and keep nothing."""
        if self._broken is not None:
            # A statement broke the transaction and the work went on: its error now, a deadlock's to be run again; any
            # other's says the database keeps none of it (PostgreSQL's COMMIT would roll back and say nothing).
            raise self._broken_error()
        if self._stamp_due and self.dialect != "sqlite":
            self._raw(self._stamp_sql())
        self._stamp_due = False
        try:
            if self.dialect == "sqlite":
                self.raw.execute("COMMIT")
            else:
                self.raw.commit()
        except Exception as e:  # The driver's errors, whatever their class.
            error = self._error(e)
            # The COMMIT was sent: whether the database kept the work is unknown, so it must not run again.
            error.at_commit = True
            if error.kind in ("gone", "connect"):
                self.broken = True
            raise error from e
        self._depth = 0

    def _stamp_sql(self):
        """The statement that raises the rankings' change number: one of BoardStamp's rows, at random, so that two saves
        do not wait for each other's COMMIT on one row (the median of MySQL's saves at 50 phones at once: 310 ms with
        one row, 21 ms with sixteen)."""
        schema = self._schema()
        table = schema.table("BoardStamp") if schema is not None else None
        slots = int(table.slots) if table is not None and table.slots else 16
        return (f"UPDATE {self.q('BoardStamp')} SET {self.q('n')} = {self.q('n')} + 1 "
                f"WHERE {self.q('slot')} = {random.randrange(slots)}")

    def _rollback(self):
        """ROLLBACK of the open transaction; a connection that is gone has none to roll back."""
        self._depth = 0
        self._stamp_due = False
        self._broken = None
        self._guards = set()
        try:
            if self.dialect == "sqlite":
                if self.raw.in_transaction:
                    self.raw.execute("ROLLBACK")
            else:
                self.raw.rollback()
        except Exception:  # A connection gone: the server ended the transaction with it.
            pass

    def _retried(self, error, attempt):
        """A short wait before the next try, growing with the try, at random."""
        self.retries += 1
        # Why, as the metrics count it: deadlock, lock_wait, serialization, busy, gone.
        self._observe("retry", why=error.kind)
        time.sleep(random.uniform(*PAUSE_MS) * attempt / 1000.0)

    def attempts(self, guard, tries=TRIES):
        """A write transaction for guard, as a loop of attempts: each is a context manager that opens the transaction,
        commits it at the block's end, and on a retryable error rolls it back and lets the loop run the block again
        (so the block holds no side effect outside the database). Inside a transaction already, one attempt that joins
        it (its guard taken too)."""
        if self._depth > 0:
            self._join(guard)
            yield Joined(self)
            return
        attempt = 0
        while True:
            attempt += 1
            started = time.monotonic()
            try:
                # A connection a lost one left closed is made again here (the server rolled back what it had).
                if self.broken and self.dialect != "sqlite":
                    self._reopen()
                self._begin(guard)
            except DbError as e:
                # A guard not taken in time (another writer held it), a connection gone before the work began: nothing
                # done yet, so the try may start again.
                self._rollback()
                again = self._again(e, attempt, tries, started)
                self._observe("transaction", guard=guard_family(guard), outcome="retried" if again else "rolled_back")
                if not again:
                    raise
                self._retried(e, attempt)
                continue
            tx = Attempt(self, guard, attempt, tries, started)
            # The caller's block runs here, inside `with tx`.
            yield tx
            if tx.state == "committed":
                self._observe("transaction", guard=guard_family(guard), outcome="committed")
                return
            if tx.state == "retry":
                self._observe("transaction", guard=guard_family(guard), outcome="retried")
                self._retried(tx.error, attempt)
                continue
            # The block was never entered (a loop left early): nothing of it may stay open.
            self._rollback()
            return

    def _again(self, error, attempt, tries, started):
        """Whether a write transaction's try that failed with error runs again: a retryable failure (SQLite's busy only
        when it came before its wait ran out), or a connection lost before the COMMIT was sent (the server rolled back
        what it had: a new connection runs the work again); never once the COMMIT was sent, nor past tries."""
        if error.kind == "busy" and self.dialect == "sqlite":
            # SQLite's busy after its whole wait is today's one wait (tests/game/lock.php); one before it is worth a try.
            error.quick = time.monotonic() - started < max(1, self.settings.lock_timeout) - 0.5
        gone = error.kind == "gone" and not error.at_commit
        if gone:
            # The connection is no more: the next try makes another.
            self.broken = True
        return (error.retryable() or gone) and not error.at_commit and attempt < tries

    def write(self, guard, work, tries=TRIES):
        """Runs work(db) in a write transaction for guard (member, player:<guid>,
        site-user:<name>, game-settings, locks, quests, mails, live-settings, webhooks, restore; "" for the global guard alone), again on a
        retryable error, up to tries times; returns what work returns."""
        result = None
        for tx in self.attempts(guard, tries):
            with tx:
                result = work(self)
        return result

    def soft(self, text, params=()):
        """A statement the transaction may lose (the play's log row): False when it failed, the transaction going on.
        On PostgreSQL under a SAVEPOINT (a failed statement there aborts the whole transaction, and its COMMIT then keeps
        nothing). A deadlock or a lock wait is no statement's own failure: it goes up, and the transaction
        runs again; nor is a connection gone or a statement the rewriter has no form for (the PHP layer's soft() alike)."""
        if self._depth > 0 and self._broken is not None:
            # A transaction a statement broke before: nothing more runs in it, not even a savepoint (PostgreSQL refuses
            # every statement there).
            raise self._broken_error()
        if self.dialect != "pgsql" or self._depth == 0:
            try:
                self.execute(text, params)
                return True
            except DbError as e:
                if e.retryable() or e.kind in ("gone", "connect", "refused"):
                    raise
                return False
        self._savepoints += 1
        point = f"odq_soft_{self._savepoints}"
        self._raw(f"SAVEPOINT {point}")
        try:
            self._run(text, params)
        except DbError as e:
            if e.retryable() or e.kind in ("gone", "connect", "refused"):
                raise
            # Back to before it: the transaction goes on, its other statements kept, and it is whole again.
            self._raw(f"ROLLBACK TO SAVEPOINT {point}")
            self._broken = None
            return False
        self._raw(f"RELEASE SAVEPOINT {point}")
        return True

    # ------------------------------------------------------------------------------------------------ the schema

    def native(self, text, params=()):
        """A statement in this dialect's own text, run as it is written (the rewriter left out; the parameters still ?
        or :name): the few forms the call site gives a dialect itself (the PHP layer's native()), and the server's own
        catalogue."""
        return self.execute(text, params, native=True)

    def table_exists(self, name):
        """True when the database has a table of that name (its own schema, the search path's on PostgreSQL)."""
        if self.dialect == "sqlite":
            return self.value("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)) is not None
        if self.dialect == "pgsql":
            # In this server's own schema only (the path also holds public, for an extension made there).
            return self.native("SELECT 1 FROM pg_tables WHERE schemaname = current_schema() AND tablename = ?",
                               (name,)).fetchone() is not None
        return self.native("SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = ?",
                           (name,)).fetchone() is not None

    def size(self):
        """The database's size in bytes, as the Database tile, the API, the command line and the metrics tell it: SQLite's
        file with its write-ahead log and the log's shared memory (file_size: what the Server page's data table counts);
        MySQL's and MariaDB's tables' data and indexes; PostgreSQL's database."""
        if self.dialect == "sqlite":
            return file_size(self.settings.path)
        if self.dialect == "pgsql":
            return int(self.native("SELECT pg_database_size(current_database())").fetchone()[0] or 0)
        return int(self.native("SELECT SUM(data_length + index_length) FROM information_schema.tables "
                               "WHERE table_schema = DATABASE()").fetchone()[0] or 0)

    def schema_version(self):
        """The schema's version this database is at (OdqSchema's newest row), None before the first migration (no table
        looked for that is not there: on PostgreSQL that would break the transaction around the look)."""
        if not self.table_exists("OdqSchema"):
            return None
        v = self.value("SELECT MAX(version) FROM OdqSchema")
        return None if v is None else int(v)

    def supported(self):
        """True when the server is one OpenDMTQ works with: MySQL 8.4, MariaDB 10.11, PostgreSQL 14 or later."""
        oldest = OLDEST.get(self.dialect)
        return oldest is None or self.version[:len(oldest)] >= oldest

    def read_only(self):
        """True when the database takes no writes (readiness says read_only then: a replica would take every read and
        lose every save): MySQL's and MariaDB's read_only or a read-only session, PostgreSQL in recovery (a standby) or
        a read-only session, a SQLite file this process may not write (or its folder, for its journal)."""
        if self.dialect == "sqlite":
            path = os.path.abspath(self.settings.path)
            return not os.access(path, os.W_OK) or not os.access(os.path.dirname(path), os.W_OK)
        if self.dialect == "pgsql":
            return bool(self.native("SELECT pg_is_in_recovery() OR current_setting('transaction_read_only') = 'on'")
                        .fetchone()[0])
        # The server's switch, and the session's own (MySQL's transaction_read_only, MariaDB 10.11's tx_read_only), read
        # one by one as text: MariaDB 11 and later say OFF or ON (and NO_LOCK, NO_LOCK_NO_ADMIN) where MySQL and older
        # MariaDB say 0 or 1, and its ON is 0 in a numeric context (ON OR 0 is 0 there).
        session = "@@session.tx_read_only" if self.dialect == "mariadb" else "@@session.transaction_read_only"
        values = self.native(f"SELECT @@global.read_only, {session}").fetchone()
        return any(str(v).upper() not in ("0", "OFF", "NONE", "") for v in values)

    # ------------------------------------------------------------------------------------------------ local times

    def local_day(self, column):
        """SQL for the local day of a time in seconds, as text YYYY-MM-DD (SQLite's date(col, 'unixepoch', 'localtime');
        the network databases' session follows this process's zone)."""
        if self.dialect == "sqlite":
            return f"date({column}, 'unixepoch', 'localtime')"
        if self.dialect == "pgsql":
            return f"to_char(to_timestamp({column}), 'YYYY-MM-DD')"
        return f"DATE_FORMAT(FROM_UNIXTIME({column}), '%Y-%m-%d')"

    def local_weekday(self, column):
        """SQL for the local day of the week of a time in seconds, as text 0 (Sunday) to 6 (strftime('%w', ...))."""
        if self.dialect == "sqlite":
            return f"strftime('%w', {column}, 'unixepoch', 'localtime')"
        if self.dialect == "pgsql":
            return f"CAST(CAST(EXTRACT(DOW FROM to_timestamp({column})) AS SMALLINT) AS TEXT)"
        return f"DATE_FORMAT(FROM_UNIXTIME({column}), '%w')"

    def local_hour(self, column):
        """SQL for the local hour of a time in seconds, as text 00 to 23 (strftime('%H', ...))."""
        if self.dialect == "sqlite":
            return f"strftime('%H', {column}, 'unixepoch', 'localtime')"
        if self.dialect == "pgsql":
            return f"to_char(to_timestamp({column}), 'HH24')"
        return f"DATE_FORMAT(FROM_UNIXTIME({column}), '%H')"


class Attempt:
    """One try of a write transaction (Database.attempts): opened before the block, committed at its end; an error the
    work run again can get past (Database._again) rolls it back and is swallowed while tries are left, so that the loop
    runs the block again."""

    def __init__(self, db, guard, attempt, tries, started):
        # The handle whose transaction this is, and the guard it took.
        self.db = db
        self.guard = guard
        # Which try this is of how many: the last one lets its error go up.
        self.attempt = attempt
        self.tries = tries
        # When the try began: SQLite's busy before its wait ran out is worth another.
        self.started = started
        # open, entered, committed, retry or failed: what the loop (Database.attempts) does next.
        self.state = "open"
        # The retryable error that ended this try, for the wait before the next.
        self.error = None

    def __getattr__(self, name):
        # Inside its block the attempt stands for the handle: tx.execute(...), tx.value(...).
        return getattr(self.db, name)

    def __enter__(self):
        self.state = "entered"
        return self.db

    def __exit__(self, kind, value, traceback):
        db = self.db
        if kind is None:
            try:
                db._commit()
                self.state = "committed"
                return False
            except DbError as e:
                # The COMMIT failed, or the statement before it that raises the change number, or a statement the work
                # let fail broke the transaction: as the block's error.
                value = e
        # Whatever went wrong, nothing of this try stays.
        db._rollback()
        error = value if isinstance(value, DbError) else None
        if error is not None and db._again(error, self.attempt, self.tries, self.started):
            # Swallowed: the loop waits a moment and runs the block again.
            self.state = "retry"
            self.error = error
            return True
        self.state = "failed"
        db._observe("transaction", guard=guard_family(self.guard), outcome="rolled_back")
        if kind is None:
            # The COMMIT failed after a block that did not: its error goes up from here.
            raise value
        return False


class Joined:
    """The one attempt of a write inside an open transaction: its errors go up to the transaction's own attempt."""

    def __init__(self, db):
        self.db = db
        self.state = "joined"

    def __getattr__(self, name):
        # The handle, as an Attempt stands for it.
        return getattr(self.db, name)

    def __enter__(self):
        return self.db

    def __exit__(self, kind, value, traceback):
        return False


# How long a pool fails at once after a connection that its server left without an answer (seconds).
SILENT = 5


class Pool:
    """The connections of one process, at most size of them (gunicorn's and waitress's threads): one handed out per
    request (get), given back at its end (put: rolled back first if a transaction was left open). SQLite's file is opened
    for each request and closed at its end, as the admin pages do today (a restore that sets a damaged file aside, or
    swaps one in, must find no connection still holding the old one)."""

    def __init__(self, settings, role="admin", size=8, timed=None, schema=None):
        # What every connection of the pool is opened with.
        self.settings = settings
        self.role = role
        self.size = size
        self.timed = timed
        self.schema = schema
        # The connections given back and waiting, and how many are out with a request.
        self._idle = []
        self._out = 0
        # One lock for both, and the wait of a request when every connection is out.
        self._lock = threading.Condition()
        # The process the connections belong to: a fork must not use its parent's.
        self._pid = os.getpid()
        # The last connection that failed after a wait, and until when the next ones fail with it at once (connect()).
        self._silent = None

    def connect(self):
        """A new connection. A server that did not answer within the connect time limit (its address silent) is not waited
        for again for SILENT seconds: a page that asks several things fails after one wait, not one each (before: 25 to 47
        seconds for a page)."""
        silent = self._silent
        if silent and time.monotonic() < silent[1]:
            e = silent[0]
            raise DbError(str(e), e.state, e.code, e.why, e.kind)
        started = time.monotonic()
        try:
            db = Database.connect(self.settings, self.role, self.timed, self.schema)
        except DbError as e:
            if time.monotonic() - started >= 1:
                self._silent = (e, time.monotonic() + SILENT)
            raise
        self._silent = None
        return db

    def _check_fork(self):
        """After a fork, the parent's connections are its own: forgotten here (not closed: that would end the
        parent's sessions)."""
        if os.getpid() != self._pid:
            self._idle = []
            self._out = 0
            self._pid = os.getpid()

    def get(self, timeout=None):
        """A connection for this request: an idle one that still answers, else a new one while fewer than size are out,
        else the first one given back (within timeout, the connection's own time limit by default)."""
        if self.settings.dialect == "sqlite":
            return Database.connect(self.settings, self.role, self.timed, self.schema)
        # How long a request waits for a connection when every one is out: as long as it would wait to connect.
        wait = self.settings.connect_timeout if timeout is None else timeout
        deadline = time.monotonic() + wait
        with self._lock:
            self._check_fork()
            while not self._idle and self._out >= self.size:
                left = deadline - time.monotonic()
                if left <= 0:
                    # The database is no slower for it: this process has its eight out (the page says it is busy).
                    raise DbError("every connection of this process is in use", kind="busy")
                self._lock.wait(left)
            # The most recently given back first: the likeliest to be alive.
            db = self._idle.pop() if self._idle else None
            self._out += 1
        try:
            # One idle for a while may have been ended by the server: asked once before it is handed out.
            if db is not None and time.monotonic() - db.used_at > IDLE_CHECK and not alive(db):
                db.close()
                db = None
            if db is None:
                db = self.connect()
            return db
        except BaseException:
            # No connection after all: its place is free for the next request.
            with self._lock:
                self._out -= 1
                self._lock.notify()
            raise

    def put(self, db):
        """A connection given back at the request's end: a transaction left open rolled back; one that failed closed."""
        if self.settings.dialect == "sqlite":
            db.close()
            return
        # A request that ended inside a transaction (an error between BEGIN and COMMIT) leaves nothing half done.
        if db.in_transaction:
            db._rollback()
        with self._lock:
            # A fork's child gives nothing back to its parent's pool.
            if os.getpid() == self._pid:
                self._out = max(0, self._out - 1)
                # Kept for the next request unless it failed for the connection's sake.
                if db.raw is not None and not db.broken and len(self._idle) < self.size:
                    self._idle.append(db)
                else:
                    db.close()
                self._lock.notify()

    def connection(self):
        """A connection for a with block: get() at its start, put() at its end."""
        return Lease(self)

    def close(self):
        """Every idle connection closed (a process that ends, a test)."""
        with self._lock:
            for db in self._idle:
                db.close()
            self._idle = []


class Lease:
    """A pooled connection for a with block (Pool.connection)."""

    def __init__(self, pool):
        self.pool = pool
        self.db = None

    def __enter__(self):
        self.db = self.pool.get()
        return self.db

    def __exit__(self, kind, value, traceback):
        self.pool.put(self.db)
        return False


def alive(db):
    """True when a connection still answers (an idle one, before it is handed out again)."""
    try:
        db._raw("SELECT 1").fetchall()
        return True
    except DbError:
        return False


def connect(settings, role="admin", timed=None, schema=None, create=False):
    """A handle on settings' database (Database.connect)."""
    return Database.connect(settings, role, timed, schema, create)
