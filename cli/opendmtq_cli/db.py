"""The database's, the cache's and the settings' commands: what the admin pages' Settings card shows and
does, from a terminal, on every install kind.

    db                                   which database the server keeps its data in, and its state
    db test [URL] [--password-file F]    whether a database answers and could take this server's data
    db move URL [--password-file F] [--replace | --use-data]
                                         the data copied there, both checked to hold the same, the server started on it;
                                         another server's data there replaced after a backup of it, or used as it is by
                                         a server with nothing of its own
    db set URL [--password-file F]       the same database reached another way: its password, its encryption, the
                                         authority's certificate, a client certificate, the time limits
    db migrate                           the database brought to this release's schema
    db dump FILE                         every table in its key's order, one JSON line a row (two databases hold the
                                         same data when their dumps are the same bytes)
    cache, cache test [URL], cache use URL, cache off, cache empty
    settings, settings set NAME VALUE, settings unset NAME
    metrics                              the server's figures, as Prometheus reads them, and a scrape for it
    db use mariadb|postgres|sqlite       Docker Compose's own (app.py): a database beside the server in a container

The work is the data layer's (tools/opendmtq_tools/data). A host install and the Windows bundle run it in this process
(their Python finds tools/ and the drivers); Docker Compose's command line, whose Python on this PC has no driver, runs
each step in the tools container (main() below, one JSON line out) and keeps the rest here: .env, the server's stop and
start, the words. Both go through Commands with a Place (where the install keeps its settings and how it stops, starts
and prepares its database) and a runner (where the steps run), so that every install says the same.

The standard library only at import time, Python 3.9 and later: the Docker command line imports this file for its words
without the data layer, and the tools container runs it from the folder the command line mounts there.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import ssl
import sys
import tempfile
import time

from . import ended

# The game player the server's own check plays as (tools/opendmtq_tools/admin/core.py CHECK_UDID): nobody's player, so
# never counted among the players.
CHECK_UDID = "opendmtq-check"

# The settings of the server's database and of its cache, as .env and the environment name them (the data layer reads
# the same: tools/opendmtq_tools/data/settings.py NAMES; the cache's CACHE_* names in server/schema/settings.json).
DATABASE_KEYS = ("DATABASE_URL", "DATABASE_PASSWORD", "DATABASE_PASSWORD_FILE", "DATABASE_PERSISTENT",
                 "DATABASE_KEY_PASSWORD", "DATABASE_KEY_PASSWORD_FILE")
CACHE_KEYS = ("CACHE_URL", "CACHE_PASSWORD", "CACHE_PASSWORD_FILE", "CACHE_KEY_PASSWORD", "CACHE_KEY_PASSWORD_FILE")
# What the server's parts read beside them (the figures' and the logs' settings), from .env on a host install and the
# Windows bundle: handed to the parts with the two lists above.
BEHAVIOUR_KEYS = ("METRICS", "METRICS_FROM", "LOG_FORMAT", "LOG_LEVEL")
PART_KEYS = DATABASE_KEYS + CACHE_KEYS + BEHAVIOUR_KEYS

# The names a database's or a key's password comes from: a move or a change writes the ones it was given and takes the
# others out, as each beats the URL's own and would outlive the database it was for.
PASSWORD_KEYS = ("DATABASE_PASSWORD", "DATABASE_PASSWORD_FILE", "DATABASE_KEY_PASSWORD", "DATABASE_KEY_PASSWORD_FILE")
CACHE_PASSWORD_KEYS = ("CACHE_PASSWORD", "CACHE_PASSWORD_FILE", "CACHE_KEY_PASSWORD", "CACHE_KEY_PASSWORD_FILE")

# The variable that names each password's file, and the one its first line goes into for a step that cannot read the
# file where it is (the tools container sees no file of this PC's outside data/).
PASSWORD_FILES = {"DATABASE_PASSWORD_FILE": "DATABASE_PASSWORD", "DATABASE_KEY_PASSWORD_FILE": "DATABASE_KEY_PASSWORD",
                  "CACHE_PASSWORD_FILE": "CACHE_PASSWORD", "CACHE_KEY_PASSWORD_FILE": "CACHE_KEY_PASSWORD"}

# A password typed at the terminal is kept in data/secrets/<this>, readable by its owner only, and named in .env by
# DATABASE_PASSWORD_FILE: .env never holds it (as Docker Compose's bundled database's password).
TYPED_PASSWORD = "database-password"
# The cache's password given in a file, kept the same way (the admin pages keep theirs under the same name).
TYPED_CACHE_PASSWORD = "cache-password"

# How the kinds are named on the terminal and in the pages.
KINDS = {"sqlite": "SQLite", "mysql": "MySQL", "mariadb": "MariaDB", "pgsql": "PostgreSQL"}
# The oldest version of each that this server works with (the data layer's OLDEST), for the words of a refusal.
OLDEST = {"mysql": "MySQL 8.4", "mariadb": "MariaDB 10.11", "pgsql": "PostgreSQL 14"}

# What each encryption mode means on the terminal (db.tls_*; prefer, the default, encrypts when the server offers it).
TLS_WORDS = {"verify": "On, its certificate checked", "on": "On, its certificate not checked", "off": "Off",
             "prefer": "When the server offers it, its certificate not checked"}

# The cache client's time limit to connect (the data layer's cache.py CONNECT_TIMEOUT), for the words of a timeout.
CACHE_CONNECT_SECONDS = 0.05

# The connection settings' own commands, for `settings set` of one of them: by the key or its family.
OWN_COMMANDS = {"DATABASE": "db move (another database) or db set (the same one)", "CACHE": "cache use",
                "PUBLIC_HOST": "host", "LISTEN_PORT": "port", "SERVER_NAME": "name", "ADMIN_PASSWORD": "password"}


# ------------------------------------------------------------------------------------------------ words

def old_schema_words(cli):
    """A database that an update has not prepared yet, and what does it."""
    return f"the database is not prepared for this release yet: {cli} db migrate does it"


def why_words(why, detail="", where=None):
    """A connection's or a target's reason in the pages' words (their db.why_* lines), for the terminal.
    where: what the reason names ({"address", "host", "name", "seconds", "dialect", "kind", "version", "v"})."""
    w = dict(where or {})
    words = {
        "refused": f"nothing answers at {w.get('address', 'that address')}",
        "name": f"the name {w.get('host', '')} is not found",
        "timeout": f"no answer from {w.get('address', 'that address')} within {w.get('seconds', 5)} seconds",
        "login": "the user or the password is not right",
        # MySQL's and MariaDB's 1045 over TLS with no client certificate: the server says the same for both.
        "login_cert": "the user or the password is not right, or the account signs in with a client certificate only",
        "no_database": f"there is no database named {w.get('name', '')}",
        # MySQL's and MariaDB's 1044: the server does not say which of the two.
        "no_access": f"there is no database named {w.get('name', '')}, or the account may not use it",
        "privileges": "the account may not make tables there",
        "public": "the account may not make tables in the public schema of a database it does not own",
        "certificate": "its certificate is not one this server trusts",
        "tls_needed": "it takes encrypted connections only",
        "no_tls": "it offers no encrypted connection",
        "no_schema": "the schema the address names is not there, or this account may not use it",
        "old": (f"the oldest version this server works with is {OLDEST.get(w.get('dialect'), '')}; that one is "
                f"{w.get('kind', '')} {version_words(w.get('version', ''))}"),
        "other_data": "it holds tables that are not OpenDMTQ's" + (f" ({detail})" if detail else ""),
        "newer": f"it was prepared by a newer OpenDMTQ (version {w.get('v') or detail})",
        "read_only": "it takes no writes (a replica)",
        # Another server's worker holds its lease there: that server runs on it now.
        "in_use": "another OpenDMTQ server is using it now",
        "driver": "the program this PC needs to reach that kind of database is not installed",
        "ca": "the authority's certificate file cannot be read",
        "client_cert": "the client certificate or its key cannot be used (a key that does not match, a wrong password)",
        "client_cert_refused": "the server refused the client certificate (expired, or of an authority it does not trust)",
        "client_cert_needed": "the server asks for a client certificate",
        "password_file": "the password's file cannot be read",
        "key_password_file": "the key password's file cannot be read",
    }
    if why in words:
        return words[why]
    # A DATABASE_URL that names nothing a server can open (url_scheme and the others): the parser's own sentence.
    if why and why.startswith("url_"):
        return detail or "the address is not one this server can use"
    # Anything else: what the driver or the tools said, as they said it.
    return detail or "no reason was given"


def where_of(look):
    """What why_words() names, from a look at a database (step_look's or step_test's answer, a step's refusal with the
    database's description)."""
    out = {"address": f"{look.get('host', '')}:{look.get('port', '')}", "host": look.get("host", ""),
           "name": look.get("name", ""), "seconds": (look.get("timeouts") or [5])[0], "dialect": look.get("dialect"),
           "kind": KINDS.get(look.get("dialect"), ""), "version": look.get("version", ""), "v": look.get("schema")}
    if not look.get("host"):
        # An answer that names no server: why_words says "that address" rather than an empty one.
        del out["address"], out["host"]
    return out


def size_words(n):
    """A number of bytes as people read it: 812 KB, 3.4 MB, 1.2 GB."""
    if n is None:
        return "unknown"
    for unit, step in (("GB", 1 << 30), ("MB", 1 << 20)):
        if n >= step:
            return f"{n / step:.1f} {unit}"
    # Below a megabyte, in whole kilobytes (an empty database is a few).
    return f"{max(1, round(n / 1024))} KB" if n else "0 KB"


def version_words(version):
    """A server's version as people name it: its numbers (MariaDB's without the 5.5.5- its protocol puts in front and
    the build it puts after: 10.11.19; MySQL's 8.4.13; PostgreSQL's 19.0 without its packager's words)."""
    text = str(version or "")
    if text.startswith("5.5.5-"):
        text = text[len("5.5.5-"):]
    m = re.match(r"[0-9]+(?:\.[0-9]+)*", text)
    return m.group(0) if m else text


def kind_words(look):
    """The database's kind as the Database group's Kind row says it (db.kind_sqlite, db.kind_server)."""
    if look.get("dialect") == "sqlite":
        return "SQLite, a file on this PC"
    return f"{KINDS.get(look.get('dialect'), look.get('dialect', ''))} {version_words(look.get('version'))}".strip()


def timeouts_words(timeouts):
    """The time limits as db.timeouts_value says them (0 for a statement is none)."""
    connect, lock, statement = timeouts
    one = f"{statement} s" if statement else "none"
    return f"connecting {connect} s, waiting for a lock {lock} s, a query {one}"


def number(n):
    """A count with its thousands marked, as the pages show it."""
    return f"{n:,}" if isinstance(n, int) else "?"


def counted(n, one, many):
    """A count with its noun, one and more: 1 play, 2 plays (its thousands marked)."""
    return f"{number(n)} {one if n == 1 else many}"


def where_shown(look):
    """A database as the move's words name it: its file, or its address without the password."""
    return look.get("path") if look.get("dialect") == "sqlite" else look.get("shown")


def last_words(text):
    """What a program said last: the server's own words with what follows them (a database's may take several lines), else its last
    line."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return ended.reason(lines) or (lines[-1] if lines else "")


# ------------------------------------------------------------------------------------------------ certificates

def certificate(path):
    """The first certificate in a PEM file (a certificate, or a chain or a bundle whose first is the one in use), as the
    pages say it: {"subject", "issuer", "names", "ends" (its day), "ends_at" (Unix time), "ended",
    "fingerprint"}, or {"problem"} for a file that cannot be read or holds none. Read with Python's own ssl, so that
    nothing new is needed for it."""
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            text = f.read()
    except OSError as e:
        return {"problem": f"cannot be read ({e.strerror or e})"}
    m = re.search(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)
    if not m:
        # A key, or anything else, where a certificate was asked for.
        return {"problem": "holds no certificate"}
    try:
        der = ssl.PEM_cert_to_DER_cert(m.group(0))
    except ValueError:
        return {"problem": "holds a certificate that cannot be read"}
    # The SHA-256 fingerprint in the form browsers and openssl show (AB:CD:...).
    digest = hashlib.sha256(der).hexdigest().upper()
    out = {"fingerprint": ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))}
    # Its subject, issuer and end, through the ssl module's own decoder of a certificate file; without it (another
    # Python), the fingerprint alone.
    decode = getattr(getattr(ssl, "_ssl", None), "_test_decode_cert", None)
    if decode is None:
        return out
    # The one certificate written apart: the decoder reads a file's first, which is the one found already.
    fd, one = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(m.group(0) + "\n")
        decoded = decode(one)
    except (ssl.SSLError, OSError, ValueError):
        return out
    finally:
        os.remove(one)

    def name(parts):
        # (('commonName', 'x'),), (('organizationName', 'y'),) as CN=x, O=y.
        short = {"commonName": "CN", "organizationName": "O", "organizationalUnitName": "OU", "countryName": "C",
                 "localityName": "L", "stateOrProvinceName": "ST"}
        return ", ".join(f"{short.get(k, k)}={v}" for rdn in parts or () for k, v in rdn)

    out["subject"] = name(decoded.get("subject"))
    out["issuer"] = name(decoded.get("issuer"))
    # The addresses it is for (its alternative names, what every browser goes by): ('DNS', 'x'), ('IP Address', 'y').
    out["names"] = [value for _, value in decoded.get("subjectAltName") or ()]
    try:
        ends = ssl.cert_time_to_seconds(decoded.get("notAfter", ""))
        out["ends"] = datetime.datetime.fromtimestamp(ends, datetime.timezone.utc).strftime("%Y-%m-%d")
        # The moment itself, for an end said ahead of time (the HTTPS group's 30 days).
        out["ends_at"] = ends
        # An ended one is said so: the connection will refuse it.
        out["ended"] = ends < time.time()
    except (ValueError, TypeError):
        pass
    return out


def certificate_words(path):
    """A certificate's line: its file, subject, end and fingerprint, as the pages show one in use."""
    c = certificate(path)
    if "problem" in c:
        return f"{path}: {c['problem']}"
    parts = [path]
    if c.get("subject"):
        parts.append(c["subject"])
    if c.get("ends"):
        parts.append(("ended " if c.get("ended") else "ends ") + c["ends"])
    parts.append("SHA-256 " + c["fingerprint"])
    return ", ".join(parts)


# ------------------------------------------------------------------------------------------------ the steps

def _layer():
    """The data layer's modules (imported here, not at the top: the Docker command line imports this file without them)."""
    from opendmtq_tools.data import db as data_db
    from opendmtq_tools.data import move as data_move
    from opendmtq_tools.data import schema as data_schema
    from opendmtq_tools.data import settings as data_settings
    return data_db, data_move, data_schema, data_settings


def described(s):
    """A database's settings as the steps hand them on: never a password or a key's password, only where each came
    from."""
    return {"dialect": s.dialect, "shown": s.shown(), "path": s.path, "host": s.host, "port": s.port, "name": s.name,
            "user": s.user, "tls": s.tls, "ca": s.ca, "cert": s.cert, "key": s.key, "password_from": s.password_from,
            "key_password_from": s.key_password_from, "schema_name": s.schema,
            "timeouts": [s.connect_timeout, s.lock_timeout, s.statement_timeout]}


def parsed(env):
    """The settings env gives (DATABASE_URL and the rest), or the parser's refusal as a step's answer."""
    _, _, _, data_settings = _layer()
    try:
        return data_settings.parse_env(env), None
    except data_settings.SettingsError as e:
        return None, {"ok": False, "why": e.why, "detail": str(e)}


def connected(s, role="cli"):
    """A tool's connection to settings s (no time limit on one statement), or the step's answer that says why not."""
    data_db, _, _, _ = _layer()
    try:
        return data_db.Database.connect(s.for_tool(), role, timed=False), None
    except data_db.DbError as e:
        return None, {"ok": False, "why": e.why or "other", "detail": str(e)}


def step_look(env):
    """The server's database as the Database group shows it: its settings (described()), state (ok, none: no SQLite file
    yet, preparing: behind this release's schema, newer: ahead of it, read_only, down), version, size, plays, players and
    schema version, and why it cannot be reached; what it holds of its own (holds: players, plays, accounts, webhooks)
    and its database id (db_id), which a move tells this server's own copies by."""
    data_db, data_move, data_schema, _ = _layer()
    s, refused = parsed(env)
    # A DATABASE_URL that names nothing a server can open: down, with the parser's own words.
    if refused:
        return dict(refused, state="down")
    out = described(s)
    # This release's schema beside the database's, and the figures left empty until the database gives them.
    out.update({"ok": True, "code_schema": data_schema.Schema.load().version, "schema": None, "size": None,
                "plays": None, "players": None, "version": ""})
    if s.dialect == "sqlite" and not os.path.isfile(s.path):
        # A new install: the server's first start makes the file.
        out["state"] = "none"
        return out
    d, refused = connected(s)
    # No connection: down, its reason (the look itself went fine: ok).
    if refused:
        out.update(refused, state="down", ok=True)
        return out
    try:
        # MariaDB told from MySQL by the server itself, whatever the URL's scheme said.
        out["dialect"] = d.dialect
        out["version"] = d.server_version
        # None before the first migration; the size by the database's own reckoning (the file, its tables, the database).
        out["schema"] = d.schema_version()
        out["size"] = d.size()
        # One state, in the order the pages say them: too old a server, a newer schema, one behind, read-only, fine.
        if not d.supported():
            out.update({"state": "down", "why": "old"})
        elif out["schema"] is not None and out["schema"] > out["code_schema"]:
            out["state"] = "newer"
        elif out["schema"] is None or out["schema"] < out["code_schema"]:
            out["state"] = "preparing"
        elif d.read_only():
            out["state"] = "read_only"
        else:
            out["state"] = "ok"
        # The figures beside the size, where the tables are there (a database not yet prepared has none).
        if out["schema"] is not None:
            for key, statement, params in (("plays", "SELECT COUNT(*) FROM PlayLog", ()),
                                           ("players", "SELECT COUNT(*) FROM Member WHERE udid IS NOT ?", (CHECK_UDID,))):
                try:
                    out[key] = int(d.value(statement, params) or 0)
                except data_db.DbError:
                    # A table a hand-made database lacks: no figure, not a failure.
                    out[key] = None
            # What it holds of its own (a server with none may take another server's data as it is), and its id.
            out["holds"] = data_move.holdings(d)
            out["db_id"] = data_move.database_id(d)
    except data_db.DbError as e:
        # Lost while looking: down, as a connection that never came.
        out.update({"state": "down", "why": e.why or "other", "detail": str(e)})
    finally:
        d.close()
    return out


def step_test(env, own_id=None, here=False, own_address=None, own_env=None, change=False):
    """Whether the database env names answers and could take this server's data (the Database group's Test, and a move's
    first step): data.move.check_target's answer, with its settings (described()) and its size when it answers. own_id:
    this server's database id (step_look's db_id), which tells a copy of its own data there from another server's. here:
    whether env names the database the server runs on now, whose worker's lease is its own: True (its own settings, or new
    ones for it), or the server's own database's look (step_look's answer) to tell it by its address. own_address: the
    server's address (PUBLIC_HOST), which tells its own data from a server's that took it as it is. own_env: the server's
    own database's environment, by which the same database under another name is known; change: that one is taken as the
    database the server runs on (a test, new settings for it), where a move refuses it. The answer says here."""
    data_db, data_move, _, _ = _layer()
    s, refused = parsed(env)
    # An address that names nothing: the parser's refusal is the test's answer.
    if refused:
        return refused
    out = dict(described(s))
    # The server's own database named by its address: the one it runs on, as a move and a test by address may name it.
    if isinstance(here, dict):
        here = same_database(out, here)
    own = parsed(own_env)[0] if own_env else None
    # The data layer's test (it answers, its version, the account's rights, what it holds and whose, a server on it),
    # over the settings' own words.
    out.update(data_move.check_target(s.for_tool(), own_id=own_id, here=bool(here), own_address=own_address or None,
                                      own=own.for_tool() if own is not None else None, change=bool(change)))
    out["size"] = None
    if out.get("ok") and s.dialect == "sqlite":
        # The file's size with its log and the log's shared memory, where there is one already (as the server's is told).
        out["size"] = data_db.file_size(s.path) if os.path.isfile(s.path) else None
    elif out.get("ok"):
        # The size the test's line names (db.tested): one more look, the answer being there already.
        d, refused = connected(s)
        if d is not None:
            try:
                out["size"] = d.size()
            finally:
                d.close()
    return out


def step_check(env, dialect):
    """The values of the server's database that a database of dialect would refuse:
    data.move.check_source's report ({"too_long", "bad_value", "not_utf8"})."""
    _, data_move, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    # Opened as a move's (its role named so to the server): the check reads every row of every table.
    d, refused = connected(s, "move")
    if refused:
        return refused
    try:
        report = data_move.check_source(d, dialect)
    finally:
        d.close()
    # The rows as lists (JSON has no tuples), each (table, column, key, start).
    return {"ok": True, "too_long": [list(r) for r in report["too_long"]],
            "bad_value": [list(r) for r in report["bad_value"]], "not_utf8": report["not_utf8"]}


def step_copy(env, target_env, work):
    """A move's copy: the source's snapshot of every table but the process' own, loaded into
    the target (prepared by the migrations already), and the two canonical dumps compared. {"ok", "rows" by table} or
    {"ok": False, "why": differ and the others, "table", "detail"}. work: the folder of the snapshot."""
    data_db, data_move, _, _ = _layer()
    # Both databases' settings first: neither is opened while the other cannot be.
    s, refused = parsed(env)
    if refused:
        return refused
    t, refused = parsed(target_env)
    if refused:
        return refused
    source, refused = connected(s, "move")
    if refused:
        return refused
    try:
        target, refused = connected(t, "move")
        if refused:
            # The side that could not be opened says so (the target, here).
            return dict(refused, side="target")
        try:
            # The snapshot's folder (beside the backups) made where it is not yet.
            os.makedirs(work, exist_ok=True)
            return {"ok": True, "rows": data_move.copy(source, target, work=work)}
        except data_move.MoveError as e:
            # differ: the first table whose dump differs, the two counts in detail.
            return {"ok": False, "why": e.why, "table": e.table, "detail": e.detail}
        except data_db.DbError as e:
            # A statement either database refused: its kind when it has no connection's reason.
            return {"ok": False, "why": e.why or e.kind, "detail": str(e)}
        finally:
            target.close()
    finally:
        source.close()


def step_dump(env, path):
    """The canonical dump of the server's database into path: {"ok", "lines"}."""
    _, data_move, data_schema, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s)
    if refused:
        return refused
    try:
        # An update whose first start is still to come: this release's tables are not all there to be read.
        if (d.schema_version() or 0) < data_schema.Schema.load().version:
            return {"ok": False, "why": "old_schema"}
        # UTF-8 with Unix line ends on every system: two dumps compare byte for byte wherever they were made.
        with open(path, "w", encoding="utf-8", newline="\n") as out:
            return {"ok": True, "lines": data_move.dump(d, out)}
    finally:
        d.close()


def step_snapshot(env, path):
    """A backup's database from the server's: a SQLite file at path holding a backup's tables, made
    from any database by one consistent read (the online backup on SQLite). {"ok", "rows" by table}."""
    data_db, data_move, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s, "backup")
    if refused:
        # With the database's description, so that its reason names it (the name not found, nothing answers at ...).
        return dict(refused, **described(s))
    try:
        return {"ok": True, "rows": data_move.snapshot(d, path)}
    except data_move.MoveError as e:
        # older or newer: the database is not at this release's schema (the server's start prepares it).
        return {"ok": False, "why": e.why, "detail": e.detail}
    except data_db.DbError as e:
        return {"ok": False, "why": e.why or e.kind, "detail": str(e)}
    finally:
        d.close()


def step_restore_into(env, path):
    """A backup's database (path: its snapshot, brought to this release's schema by setup-db.php --snapshot) restored
    into the server's network database in one transaction under the restore guard, today's tokens, accounts, webhooks,
    sign-ins, numbers, broadcast switches and settings kept. {"ok", "rows" by table, "known": what the owner has to know of the
    kept (data/move.py put_kept())}."""
    data_db, data_move, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s, "restore")
    if refused:
        # With the database's description, as the backup's (step_snapshot).
        return dict(refused, **described(s))
    try:
        rows, known = data_move.restore_into(d, path)
        return {"ok": True, "rows": rows, "known": known}
    except data_move.MoveError as e:
        return {"ok": False, "why": e.why, "detail": e.detail}
    except data_db.DbError as e:
        return {"ok": False, "why": e.why or e.kind, "detail": str(e)}
    finally:
        d.close()


def step_forget_place(env):
    """Another server's records of where it ran (its address, its moves: data/move.py SERVER_PLACE) taken out of the
    database env names, which this server now takes as it is: {"ok", "forgot": how many}."""
    data_db, data_move, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s, "move")
    if refused:
        return dict(refused, **described(s))
    try:
        return {"ok": True, "forgot": data_move.forget_place(d)}
    except data_db.DbError as e:
        return {"ok": False, "why": e.why or e.kind, "detail": str(e)}
    finally:
        d.close()


def registry_path():
    """server/schema/settings.json, beside the schema the data layer reads (OPENDMTQ_SCHEMA's folder, the images'
    OPENDMTQ_APP/schema, or the repository's)."""
    _, _, data_schema, _ = _layer()
    named = os.environ.get("OPENDMTQ_SCHEMA")
    folder = os.path.dirname(named) if named else data_schema.schema_folder()
    return os.path.join(folder, "settings.json")


def step_registry():
    """The settings' registry (server/schema/settings.json's "settings": key, kind, default, choices, secret, about)."""
    with open(registry_path(), encoding="utf-8") as f:
        return {"ok": True, "settings": json.load(f)["settings"]}


def step_kept_settings(env, names):
    """The behaviour settings the database keeps (ServerState: name = the setting's key, value = its JSON text, as the
    metrics and the admin pages read them): {"kept": {name: value}} of those it has."""
    data_db, _, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s)
    if refused:
        return refused
    kept = {}
    try:
        for name in names:
            try:
                raw = d.value("SELECT value FROM ServerState WHERE name = ?", (name,))
            except data_db.DbError:
                # Not prepared yet (no ServerState): nothing kept there.
                raw = None
            try:
                value = json.loads(raw) if isinstance(raw, str) else None
            except ValueError:
                value = None
            # A text value is a setting's; anything else there is no setting of these.
            if isinstance(value, str) and value:
                kept[name] = value
    finally:
        d.close()
    return {"ok": True, "kept": kept}


def step_keep_setting(env, name, value):
    """A behaviour setting kept in the database (value None: taken out, back to its default), where the pages keep it."""
    data_db, _, _, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    d, refused = connected(s)
    if refused:
        return refused
    try:
        if value is None:
            d.execute("DELETE FROM ServerState WHERE name = ?", (name,))
        else:
            # One row a setting, written whole, with the moment it changed.
            d.execute("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE "
                      "SET value = excluded.value, changed_at = excluded.changed_at",
                      (name, json.dumps(value), int(time.time())))
        return {"ok": True}
    except data_db.DbError as e:
        return {"ok": False, "why": e.why or e.kind, "detail": str(e)}
    finally:
        d.close()


def _cache_layer():
    """The cache's module of the data layer (tools/opendmtq_tools/data/cache.py), or None in tools from before it."""
    try:
        from opendmtq_tools.data import cache as data_cache
    except ImportError:
        return None
    return data_cache


def cache_described(s):
    """A cache's settings as the steps hand them on: never its password."""
    return {"kind": s.kind, "shown": s.shown(), "host": getattr(s, "host", ""), "port": getattr(s, "port", 0),
            "db": getattr(s, "db", 0), "prefix": getattr(s, "prefix", ""), "tls": getattr(s, "tls", "off"),
            "ca": getattr(s, "ca", ""), "cert": getattr(s, "cert", ""), "user": getattr(s, "user", ""),
            "password_from": getattr(s, "password_from", "")}


def cache_parsed(env):
    """The cache's settings env gives, or the step's answer that says why there are none to use."""
    data_cache = _cache_layer()
    if data_cache is None:
        return None, {"ok": False, "why": "no_cache_layer", "detail": "these tools have no cache"}
    try:
        return data_cache.parse_env(env), None
    except data_cache.CacheSettingsError as e:
        return None, {"ok": False, "why": e.why, "detail": str(e)}


def step_cache_look(env):
    """The cache as the Cache group shows it: its settings, and the store's answer (server, version, memory, keys)."""
    s, refused = cache_parsed(env)
    if refused:
        return refused
    out = dict(cache_described(s), ok=True)
    if s.kind == "none":
        return out
    data_cache = _cache_layer()
    out["test"] = data_cache.test(s)
    if out["test"].get("ok"):
        cache = data_cache.Cache(s)
        try:
            out["info"] = cache.info()
        finally:
            cache.close()
    return out


def step_cache_test(env):
    """The Cache group's Test of the store env names: the cache module's own test ({"ok", "ms", "server", "version"} or
    {"ok": False, "why", "detail"}), with its settings."""
    s, refused = cache_parsed(env)
    if refused:
        return refused
    if s.kind == "none":
        return {"ok": False, "why": "none", "detail": "no cache is set"}
    return dict(cache_described(s), **_cache_layer().test(s))


def step_cache_empty(env):
    """Every key under the server's prefix gone (the Cache group's Empty the cache): {"ok", "keys"}."""
    s, refused = cache_parsed(env)
    if refused:
        return refused
    if s.kind == "none":
        return {"ok": False, "why": "none", "detail": "no cache is set"}
    cache = _cache_layer().Cache(s)
    try:
        n = cache.empty()
    finally:
        cache.close()
    if n is None:
        return {"ok": False, "why": cache.why() or "other", "detail": "the cache did not answer"}
    return {"ok": True, "keys": n}


def step_signin(env, what, at, args):
    """One step of the sign-in services' commands (signin.py) on the server's database: what signin/command.py's act() answers.
    at: how people reach this server ({"host", "https"})."""
    _, _, data_schema, _ = _layer()
    from opendmtq_tools import windows_client
    from opendmtq_tools.signin import command
    s, refused = parsed(env)
    if refused:
        return refused
    if s.dialect == "sqlite" and not os.path.isfile(s.path):
        # A new install: the server's first start makes the file.
        return {"ok": False, "why": "none"}
    d, refused = connected(s)
    if refused:
        return dict(described(s), **refused)
    try:
        # A database from before this release has no place for the services.
        if (d.schema_version() or 0) < data_schema.Schema.load().version:
            return {"ok": False, "why": "old_schema"}
        return command.act(d, what, windows_client.site_url(at["https"], at["host"]), args)
    except _layer()[0].DbError as e:
        return dict(described(s), ok=False, why=e.why or "other", detail=str(e))
    finally:
        d.close()


def step_game(env, who, calls):
    """The admin pages' routes for the game's commands (game.py): calls [[a route's name, its path's parts, its body]], each in turn until
    one is refused. {"ok", "answers"}, or what stopped it: the route's own code and words ("code", "says"), or the database's why."""
    _, _, data_schema, _ = _layer()
    s, refused = parsed(env)
    if refused:
        return refused
    if s.dialect == "sqlite" and not os.path.isfile(s.path):
        return {"ok": False, "why": "none"}
    d, refused = connected(s)
    if refused:
        return dict(described(s), **refused)
    try:
        if (d.schema_version() or 0) < data_schema.Schema.load().version:
            return {"ok": False, "why": "old_schema"}
    finally:
        d.close()
    # The pages' own modules read where everything is from the environment as they are loaded.
    os.environ.update(env)
    from opendmtq_tools.admin import command
    answers = []
    for name, parts, body in calls:
        answer = command.call(name, who, parts, body)
        if not answer["ok"]:
            return dict(answer, answers=answers)
        answers.append(answer["answer"])
    return {"ok": True, "answers": answers}


# Every step by its name, for the tools container's main() and the runner in this process.
STEPS = {"look": step_look, "test": step_test, "check": step_check, "copy": step_copy, "dump": step_dump,
         "snapshot": step_snapshot, "restore-into": step_restore_into, "forget-place": step_forget_place,
         "registry": step_registry, "kept-settings": step_kept_settings, "keep-setting": step_keep_setting,
         "cache-look": step_cache_look, "cache-test": step_cache_test, "cache-empty": step_cache_empty,
         "sign-in": step_signin, "game": step_game}


class InProcess:
    """The steps in this process (a host install, the Windows bundle): their Python finds the data layer."""

    def run(self, step, *args):
        return STEPS[step](*args)


class Container:
    """The steps in Docker Compose's tools container: call(the step as JSON) runs main() there and gives back what it
    printed (the command line's system.db_step). The step's inputs go in on its standard input, so that a password never
    stands on a command line and a long certificate is no longer than what is taken."""

    def __init__(self, call):
        self.call = call

    def run(self, step, *args):
        r = self.call(json.dumps({"step": step, "args": list(args)}))
        # The step's answer is its last line of JSON; what came before it (compose's own words, a warning) is not.
        for line in reversed((r.stdout or "").splitlines()):
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            if isinstance(answer, dict):
                return answer
        # No answer at all: what the container said instead, for the words.
        said = ((r.stderr or "") + (r.stdout or "")).strip()[-600:]
        return {"ok": False, "why": "tools", "detail": said or f"the tools container ended with {r.returncode}"}


def main(argv=None):
    """The tools container's entry (Docker Compose's command line runs it there): the step its standard input names, its
    answer as one JSON line. 0 when the step ran (its answer says how it went), 1 when it could not run at all."""
    asked = json.loads(sys.stdin.read() or "{}")
    try:
        answer = STEPS[asked["step"]](*asked.get("args", []))
    except Exception as e:  # noqa: BLE001 - whatever stopped the step, the command line says it in words
        print(json.dumps({"ok": False, "why": "tools", "detail": f"{type(e).__name__}: {e}"}))
        return 1
    print(json.dumps(answer))
    return 0


# ------------------------------------------------------------------------------------------------ the install

def before_start(place):
    """What a start does about the server's SQLite file before anything uses it (Place.before_start): an older release's is kept as a
    backup before its tables change, said in a line. Returns the words for a damaged one, "" for a whole one."""
    found = place.before_start()
    if found.get("kept"):
        place.ok(f"the database as it was before this release is kept as the backup {found['kept']}")
    elif found.get("why"):
        place.warn(f"the database before this release could not be kept as a backup ({found['why']}); this goes on")
    return damaged_words(found["damaged"], place.cli) if found.get("damaged") else ""


def damaged_words(found, cli):
    """What is said of a damaged database: SQLite's words for it and the command that puts it right (found: those words, and the newest
    backup that holds the server's data or ""). The repair says the same (tools/opendmtq_tools/repair.py damaged_words(): the two
    packages do not import each other, and a test keeps them the same)."""
    detail, newest = found
    if newest:
        return f"the database is damaged ({detail}). The newest backup puts the data back: {cli} restore {newest}"
    return (f"the database is damaged ({detail}). No backup of this server's is here to put back; {cli} delete-data database --no-backup "
            "puts a new, empty database in its place and keeps the damaged one beside it")


class Place:
    """Where an install keeps what these commands read and change, and how it stops, starts and prepares its database.
    The host program and the Docker command line each give one (host/opendmtq_host/database.py, cli/opendmtq_cli/app.py);
    the defaults are a host install's, where the steps see this PC's own paths."""

    # The command people type, for the messages that name one (./opendmtq, OpenDMTQ.exe).
    cli = "./opendmtq"
    # compose: the steps run in a container that sees data/ as /data; host: on this PC.
    kind = "host"

    def values(self):
        """.env's settings."""
        raise NotImplementedError

    def save(self, updates, drop=()):
        """.env's settings changed: drop taken out (but what updates writes), then updates written."""
        raise NotImplementedError

    def environ(self):
        """The data layer's environment for the server's database and cache, as the steps see it: the process's own over
        .env's, the install's own SQLite file and folders."""
        raise NotImplementedError

    def for_steps(self, env):
        """env as the steps see it: a host install's as it is (the Docker command line reads the password files here and
        names data/ as the container does)."""
        return env

    def url_for_steps(self, url):
        """A DATABASE_URL or CACHE_URL as the steps see its files (ca=, cert=, key=)."""
        return url

    def on_this_pc(self, path):
        """A path a step names, on this PC."""
        return path

    def default_sqlite(self):
        """The install's own SQLite file, as the steps see it (sqlite: alone names it)."""
        raise NotImplementedError

    def secrets(self):
        """The folder a typed password is kept in, on this PC (data/secrets)."""
        raise NotImplementedError

    def secrets_ready(self):
        """data/secrets made, its owner's alone (0700): its path on this PC, for a password kept there."""
        folder = self.secrets()
        os.makedirs(folder, exist_ok=True)
        # The folder too: nobody else lists what is kept there.
        os.chmod(folder, 0o700)
        return folder

    def files_problem(self, key, url, password_file=None):
        """Why the server's parts would not read a file the address in key (DATABASE_URL, CACHE_URL) names (ca=, cert=,
        key=), or the password's file given with it, or None: a host install's programs read this PC's own files."""
        return None

    def work(self):
        """The folder a move's snapshot goes into, as the steps see it (beside the backups: a database may be larger than
        the system's temporary folder)."""
        raise NotImplementedError

    def scratch(self, name):
        """A file of the steps' own for a moment, beside the backups: (as the steps see it, on this PC), its folder made."""
        here = os.path.join(self.on_this_pc(self.work()), name)
        os.makedirs(os.path.dirname(here), exist_ok=True)
        # The steps' own name for the same file (a container sees data/ elsewhere); "/" joins a container's path.
        there = self.work().rstrip("/\\") + ("/" if "/" in self.work() else os.sep) + name
        return there, here

    def running(self):
        """True while the server runs."""
        raise NotImplementedError

    def stop(self):
        """The server stopped (a move's copy needs nothing written meanwhile)."""
        raise NotImplementedError

    def start(self):
        """The server started, with .env as it is now."""
        raise NotImplementedError

    def restart(self):
        """A running server's parts started again, to take what changed in .env (they read it at their start)."""
        if self.running():
            self.say("Starting the server again with it")
            self.stop()
            self.start()

    def migrate(self, environ, args):
        """php setup-db.php with args on the database environ names: (exit status, what it said)."""
        raise NotImplementedError

    def before_start(self):
        """What a start has to know and do of the server's SQLite file (opendmtq_tools.repair before_start()): {"damaged", "kept", "why"},
        {} where there is nothing."""
        return {}

    def unheard(self, key):
        """Words for a setting the server's parts would not get from .env on this install, or None (a host install's
        programs get every one: database.part_settings)."""
        return None

    def fetch(self, path, token=None):
        """The server's answer at path on its one port, from this PC: (status, body as text)."""
        raise NotImplementedError

    def address(self):
        """The server's address on its one port (PUBLIC_HOST)."""
        return self.values().get("PUBLIC_HOST", "")

    # How the server is started with this release, for a sentence's end.
    start_words = "start it"

    # The terminal's lines: each command line gives its own (their ok(), warn(), die() and look.rows()).
    def ok(self, msg):
        print(msg)

    def warn(self, msg):
        print(msg)

    def say(self, msg=""):
        print(msg)

    def rows(self, pairs):
        for label, value in pairs:
            print(f"{label}: {value[0] if isinstance(value, tuple) else value}")

    def die(self, msg):
        raise SystemExit(msg)


def url_files(url):
    """The files a DATABASE_URL or CACHE_URL names, [(option, path)]: its authority (ca=), its client certificate
    (cert=) and that one's key (key=), each decoded as the data layer decodes an option (a "+" stays one)."""
    import urllib.parse
    # Each option after a "?" or an "&", as the layers split them (a password before the options is no option).
    return [(m.group(1), urllib.parse.unquote(m.group(2))) for m in re.finditer(r"[?&](ca|cert|key)=([^&]*)", url or "")
            if m.group(2)]


def sqlite_alone(url):
    """True for a target that names this install's own SQLite file: sqlite: (or sqlite) with no path."""
    return (url or "").strip().lower() in ("sqlite", "sqlite:", "sqlite://")


def same_database(a, b):
    """True when two looks (described()) name one database: the same file, or the same server, database and schema (a
    mysql:// address of a MariaDB server and a mariadb:// one of it are the same)."""
    if (a.get("dialect") == "sqlite") != (b.get("dialect") == "sqlite"):
        return False
    if a.get("dialect") == "sqlite":
        return os.path.normcase(os.path.abspath(a.get("path", ""))) == os.path.normcase(os.path.abspath(b.get("path", "")))
    # MySQL and MariaDB answer the same addresses: a URL's scheme does not make two databases of one.
    family = {"mysql": "mysql", "mariadb": "mysql", "pgsql": "pgsql"}
    return (family.get(a.get("dialect")) == family.get(b.get("dialect")) and str(a.get("host", "")).lower() ==
            str(b.get("host", "")).lower() and int(a.get("port") or 0) == int(b.get("port") or 0) and
            a.get("name") == b.get("name") and (a.get("schema_name") or "") == (b.get("schema_name") or ""))


def install_relative(path, root):
    """path as .env names a file of the install's: relative to its folder (root: where data/ is) when it is in it, with
    forward slashes on every system (PHP, Python and Docker Compose read them alike); elsewhere as it is."""
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    except ValueError:
        # Another drive (Windows): only an absolute path names it.
        return path
    if rel == os.curdir or rel.split(os.sep)[0] == os.pardir:
        return path
    return rel.replace(os.sep, "/")


def read_first_line(path):
    """A password file's first line (as the data layer reads it), or None when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return re.split(r"\r?\n", f.read().decode("utf-8", "replace"), maxsplit=1)[0]
    except OSError:
        return None


# What deleting the database's part of the data leaves, said before the question as the Server page has it.
DELETE_KEEPS = ("Players, their records, quests done and mails, and the site's accounts go.\n"
                "Locks, quests, prices, settings, mails for new players, planned mails, webhooks, API tokens and sign-in services stay.")
# And of a damaged SQLite file, which nothing can be taken from.
DELETE_DAMAGED = "The database is damaged: a new, empty one takes its place, and the damaged file is kept beside it."


def read_secret(path):
    """The first line of a file that its owner made for a command (--password-file and the like), or None when it cannot be read:
    without the mark an editor puts at its start, and read as Windows PowerShell's > writes it (UTF-16). What a command keeps of it
    goes into a file of the server's own."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    wide = data[:2] in (b"\xff\xfe", b"\xfe\xff")
    return re.split(r"\r?\n", data.decode("utf-16" if wide else "utf-8-sig", "replace"), maxsplit=1)[0]


def ask_password(prompt):
    """A password typed at the terminal (hidden), '' for none; None without a terminal."""
    if not (sys.stdin and sys.stdin.isatty()):
        return None
    import getpass
    try:
        return getpass.getpass(prompt)
    except EOFError:
        return None


# ------------------------------------------------------------------------------------------------ the commands

class Commands:
    """The commands (the module's docstring), the same words on every install: place is where the install keeps its
    settings, runner where the steps run."""

    def __init__(self, place, runner):
        self.place = place
        self.runner = runner

    # ---------------------------------------------------------------------------------------- reading settings

    def source_of(self, key, values=None):
        """Where a setting comes from, in the settings card's short words (set.src_*): Environment, .env or Default."""
        values = self.place.values() if values is None else values
        if os.environ.get(key, "") != "":
            return "Environment"
        if values.get(key, "") != "":
            return ".env"
        return "Default"

    def fixed_by_environment(self, keys):
        """The first of keys the process's environment sets: a change in .env would not count over it."""
        return next((k for k in keys if os.environ.get(k, "") != ""), None)

    def files_check(self, key, url, password_file=None):
        """Stops on a file the server's parts would not find (a certificate outside the folder their containers see, a
        password's file they cannot read), before anything is asked."""
        problem = self.place.files_problem(key, url, password_file)
        if problem:
            self.place.die(problem)

    def target(self, url, password_file=None, ask=True):
        """The database a move, a change or a test names: (the layer's environment for it as the steps see it, .env's
        lines for it (None: taken out), the password to keep for it or None). url sqlite: alone is this install's own
        file. The password from password_file, else the URL's own, else typed at the terminal for an account named
        without one; one from a file or typed is kept in data/secrets at the switch (keep_typed), which .env names."""
        url = (url or "").strip()
        root = self.place.environ().get("OPENDMTQ_ROOT", "")
        if sqlite_alone(url):
            # This install's own file: DATABASE_URL taken out of .env, as before 0.12.0.
            return {"OPENDMTQ_DB": self.place.default_sqlite(), "OPENDMTQ_ROOT": root}, {"DATABASE_URL": None}, None
        if self.place.kind == "compose" and url.lower().startswith("sqlite:"):
            # The containers see one SQLite file of the server's: data/state/dmtq.db3.
            self.place.die("On Docker Compose the server's SQLite file is data/state/dmtq.db3: "
                           f"{self.place.cli} db move sqlite: moves the data back there")
        # The password's file is read here and kept in data/secrets: only the address's own files go to the parts.
        self.files_check("DATABASE_URL", url)
        env = {"DATABASE_URL": self.place.url_for_steps(url), "OPENDMTQ_ROOT": root}
        updates = {"DATABASE_URL": url}
        typed = None
        if password_file:
            password = read_secret(password_file)
            if password is None:
                self.place.die(f"cannot read the password's file {password_file}")
            # The steps get the password itself; at the switch it is kept in data/secrets, which .env names: a file
            # elsewhere (a home folder) would not come with data/ and .env to another PC, nor stay where it was.
            env["DATABASE_PASSWORD"] = password
            typed = password
        elif ask and re.match(r"^(mysql|mariadb|postgres|postgresql)://[^:@/?]+@", url, re.I):
            # An account named without its password, on a terminal: asked once, kept in a file of its own at the switch.
            typed = ask_password(f"Password for {url.split('://', 1)[1].split('@', 1)[0]} (Enter for none): ")
            if typed:
                env["DATABASE_PASSWORD"] = typed
        return env, updates, typed

    def keep_typed(self, password, name=TYPED_PASSWORD):
        """A password typed at the terminal or read from a file given, kept in data/secrets/<name> (database-password,
        cache-password; its owner only): how .env names it, from the install's folder (data/secrets/<name>), so that
        data/ and .env taken to another folder or PC keep naming it (the data layers and Docker Compose read a relative
        one from there)."""
        folder = self.place.secrets_ready()
        from . import env as env_file
        path = os.path.join(folder, name)
        # The file the folder owner's (write_private): the user the server's parts run as.
        env_file.write_private(path, password + "\n")
        return install_relative(path, os.path.dirname(os.path.dirname(folder)))

    # ---------------------------------------------------------------------------------------- db

    def look_lines(self, look):
        """The Database group's rows for the terminal: kind, where, encryption, certificates, time limits, state, size,
        schema, where it is set."""
        rows = [("Database", kind_words(look) if look.get("version") or look.get("dialect") == "sqlite"
                 else KINDS.get(look.get("dialect"), "?"))]
        if look.get("dialect") == "sqlite":
            rows.append(("Where", self.place.on_this_pc(look.get("path", ""))))
        else:
            rows.append(("Where", look.get("shown", "")))
            rows.append(("Encryption", TLS_WORDS.get(look.get("tls"), look.get("tls", ""))))
            # The certificates in use: what each is and when it ends, never a key.
            if look.get("ca"):
                rows.append(("Authority", certificate_words(look["ca"])))
            if look.get("cert"):
                rows.append(("Client certificate", certificate_words(look["cert"])))
            if look.get("password_from"):
                # Where the server's parts read it: DATABASE_PASSWORD_FILE counts over DATABASE_PASSWORD (the steps of
                # Docker Compose's command line get the file's line as DATABASE_PASSWORD: the file is still the source).
                source = look["password_from"]
                if source == "env" and self.source_of("DATABASE_PASSWORD_FILE") != "Default":
                    source = "file"
                rows.append(("Password", {"file": "from its file (DATABASE_PASSWORD_FILE)", "env": "DATABASE_PASSWORD",
                                          "url": "in the address"}.get(source, source)))
            rows.append(("Time limits", timeouts_words(look.get("timeouts") or [5, 5, 30])))
        state = look.get("state")
        if state == "ok":
            rows.append(("State", ("Connected", "ok")))
        elif state == "none":
            rows.append(("State", ("Made at the server's first start", "warn")))
        elif state == "preparing":
            rows.append(("State", ("Being prepared for this version", "warn")))
        elif state == "read_only":
            rows.append(("State", ("Read-only: scores are not being saved", "bad")))
        elif state == "newer":
            rows.append(("State", (f"Prepared by a newer OpenDMTQ (version {look.get('schema')})", "bad")))
        else:
            rows.append(("State", (f"Cannot connect: {why_words(look.get('why'), look.get('detail', ''), where_of(look))}",
                                   "bad")))
        if look.get("size") is not None:
            size = size_words(look["size"])
            if look.get("plays") is not None and look.get("players") is not None:
                size = f"{size}, {counted(look['plays'], 'play', 'plays')}, {counted(look['players'], 'player', 'players')}"
            rows.append(("Size", size))
        if look.get("schema") is not None:
            rows.append(("Schema", f"version {look['schema']}"))
        rows.append(("Set in", self.source_of("DATABASE_URL")))
        return rows

    def show(self):
        """./opendmtq db: the server's database and its state; 1 when it cannot be used."""
        look = self.runner.run("look", self.place.environ())
        self.place.rows(self.look_lines(look))
        # A state the server starts on (one not made or not prepared yet included) is no failure of the command.
        return 0 if look.get("state") in ("ok", "none", "preparing") else 1

    def own_address(self):
        """The server's address (PUBLIC_HOST, as .env or the process names it), or None: every start notes its server's
        address in its database, which tells this server's data from a server's that took it as it is."""
        return (os.environ.get("PUBLIC_HOST") or self.place.values().get("PUBLIC_HOST") or "").strip() or None

    def test(self, url=None, password_file=None):
        """./opendmtq db test [URL]: the database answers, and could take this server's data (the server's own without
        a URL)."""
        # Another database by its address, or the server's own as its settings name it.
        env = self.target(url, password_file)[0] if url else self.place.environ()
        # This server's own database id and what it keeps, for another database: its own data there (the database it
        # runs on, an earlier copy from a move) is told from another server's, as a move tells it.
        own = self.runner.run("look", self.place.environ()) if url else {}
        # The server's own (no address, or an address that names it) is the one it runs on: its worker's lease there is
        # its own. Another database with a lease is another server's, whatever data it holds; whose data is there, by
        # the server's address too.
        t = self.runner.run("test", env, own.get("db_id"), own if url else True, self.own_address(),
                            self.place.environ() if url else None, True)
        if t.get("why") == "same":
            # The database in use, reached by another name: it answers, and it is this server's.
            t = dict(t, ok=True, here=True)
        if not t.get("ok"):
            # Why it cannot be used, which a database that answered says too (in use, encrypted connections only).
            self.place.die(f"The database cannot be used: {why_words(t.get('why'), t.get('detail', ''), where_of(t))}")
        # db.tested: its time, kind, version and size (a SQLite file answers without a time of its own); another database
        # that holds no data is said to be empty (an empty PostgreSQL database is megabytes of its own catalogue).
        size = f", {size_words(t['size'])}" if t.get("size") is not None else ""
        if url and not t.get("has_data") and not t.get("own") and not t.get("here"):
            size = ", empty"
        if t.get("dialect") == "sqlite":
            self.place.ok(f"SQLite {t.get('version', '')}{size}: {self.place.on_this_pc(t.get('path', ''))}.")
        else:
            self.place.ok(f"The database answered in {t.get('ms')} ms: {KINDS.get(t.get('dialect'), '')} "
                          f"{version_words(t.get('version'))}{size}.")
        if url and t.get("here"):
            # The database the server keeps its data in now, by this address.
            self.place.say("It is the database the server keeps its data in.")
        elif url and t.get("dialect") != "sqlite" and t.get("own"):
            # This server's own data there: a move there replaces it without a question (the source holds it all).
            self.place.say("It holds an earlier copy of this server's data.")
        elif url and t.get("dialect") != "sqlite" and t.get("has_data"):
            # Another server's data, by what it holds, and what a move there would ask first, as the move says it.
            holds = t.get("holds") or {}
            there = (f"It holds another OpenDMTQ server's data ({counted(holds.get('players', 0), 'player', 'players')}, "
                     f"{counted(holds.get('plays', 0), 'play', 'plays')})")
            if not any((own.get("holds") or {}).values()):
                # A server with nothing of its own yet may take that data as it is.
                self.place.say(f"{there}: a move there uses it with --use-data, or replaces it with --replace after a "
                               "backup of it.")
            else:
                self.place.say(f"{there}: a move there replaces it with --replace, after a backup of it.")
        return 0

    def move(self, url, password_file=None, replace=False, use_data=False):
        """./opendmtq db move URL: the server's data copied to another database, both checked to hold the same, and the
        server started on it. The data in the old one stays as it was. Another OpenDMTQ server's data
        there: replaced with --replace, after a backup of it beside this server's; or, on a server with nothing of its
        own yet (no player, play, account or webhook), used as it is with --use-data. A copy of this server's own data
        there (an earlier move) is replaced without asking; a database another running server works on is refused."""
        fixed = self.fixed_by_environment(DATABASE_KEYS)
        if fixed:
            self.place.die(f"{fixed} is set in the environment, which .env does not change; set the new database there")
        if replace and use_data:
            self.place.die("--replace and --use-data do opposite things: give one of them")
        # The server's parts must be told the new database at all, before anything is asked of either.
        if not sqlite_alone(url) and self.place.unheard("DATABASE_URL"):
            self.place.die(f"{self.place.unheard('DATABASE_URL')}; nothing changed")
        if not sqlite_alone(url):
            self.files_check("DATABASE_URL", url)
        source = self.runner.run("look", self.place.environ())
        if source.get("state") == "preparing":
            # A database an older release left (its SQLite file, say): brought to this release's schema first, as the
            # server's own start would at once (the migrations, under their lock).
            self.place.say("Preparing this server's database for this version")
            code, said = self.place.migrate(self.place.environ(), ["--migrate-only"])
            if code != 0:
                self.place.die("The move stopped: this server's own database could not be prepared for this version"
                               + (f" ({last_words(said)})" if last_words(said) else "") + ". Nothing changed.")
            source = self.runner.run("look", self.place.environ())
        # A server with no data yet (no SQLite file before its first start): nothing to copy, the new database is chosen
        # (the first setup's choice).
        fresh = source.get("state") == "none"
        # Else a source the copy can read whole: at this release's schema (its snapshot's tables are the target's).
        if not fresh and source.get("state") not in ("ok", "read_only"):
            whys = {"preparing": f"it is not prepared for this version yet: {self.place.cli} db migrate prepares it",
                    "newer": "it was prepared by a newer OpenDMTQ"}
            why = whys.get(source.get("state")) or why_words(source.get("why"), source.get("detail", ""), where_of(source))
            self.place.die(f"The move stopped: this server's own database cannot be copied ({why}). Nothing changed.")
        was = self.place.on_this_pc(where_shown(source))
        env, updates, typed = self.target(url, password_file)

        def stopped(why):
            # The one way a move ends early: why, and that nothing changed.
            self.place.die(f"The move stopped: {why}. Nothing changed: the server keeps its data in {was}.")

        self.place.say("Testing the new database")
        # The server's own database named again is said as such just after; another one with a lease is another
        # server's, even one that took this server's data and shares its id (whose data it is, by the address too).
        t = self.runner.run("test", env, source.get("db_id"), source, self.own_address(), self.place.environ())
        if not fresh and (t.get("why") == "same" or same_database(t, source)):
            # Asked for what is so already: said, and nothing to do (as `host` with the address in use).
            self.place.ok(f"The server keeps its data in {was} already.")
            return 0
        if not t.get("ok"):
            stopped(why_words(t.get("why"), t.get("detail", ""), where_of(t)))
        to = self.place.on_this_pc(where_shown(t))
        # Another server's data there (has_data: an earlier copy of this server's own is no one else's).
        other = bool(t.get("has_data")) and t.get("dialect") != "sqlite"
        # A server with nothing of its own yet: before its first start, or with no player, play, account or webhook.
        nothing_own = fresh or not any((source.get("holds") or {}).values())
        if other:
            holds = t.get("holds") or {}
            there = (f"That database holds another OpenDMTQ server's data ({counted(holds.get('players', 0), 'player', 'players')}, "
                     f"{counted(holds.get('plays', 0), 'play', 'plays')}).")
            replacing = (f"to replace it with this server's, a backup of it made first: {self.place.cli} db move {url} "
                         "--replace")
            if use_data and not nothing_own:
                self.place.die("Nothing changed: only a server with no players, plays, accounts or webhooks of its own "
                               "takes another server's data as it is; " + replacing)
            if not (use_data or replace):
                if nothing_own:
                    self.place.die(f"{there} To use that data: {self.place.cli} db move {url} --use-data; {replacing}")
                self.place.die(f"{there} To replace it with this server's, a backup of it made first: "
                               f"{self.place.cli} db move {url} --replace")
        if other and use_data:
            return self.use_there(env, updates, typed, t, to, was)
        if fresh and not (other and replace):
            return self.choose(env, updates, typed, t, to)
        if fresh:
            # Replaced with this server's, which has none yet: its own file made first (as its first start makes it),
            # then copied there as any move's.
            self.place.say("Preparing this server's database")
            code, said = self.place.migrate(self.place.environ(), ["--migrate-only"])
            if code != 0:
                stopped("this server's own database could not be made: " + (last_words(said) or f"exit {code}"))
            source = self.runner.run("look", self.place.environ())
        self.place.say("Checking this server's data")
        report = self.runner.run("check", self.place.environ(), t.get("dialect"))
        if not report.get("ok"):
            stopped(why_words(report.get("why"), report.get("detail", ""), where_of(source)))
        for kind in ("too_long", "bad_value"):
            if report.get(kind):
                tables = sorted({r[0] for r in report[kind]})
                # The rows named (up to ten), each by its table, key and value's start.
                rows = "; ".join(f"{r[0]} {r[2]}: {r[1]} {r[3]!r}" for r in report[kind][:10])
                what = ("values are longer than the new database takes" if kind == "too_long" else
                        "values are no numbers where the new database takes numbers")
                stopped(f"{len(report[kind])} {what} ({', '.join(tables)}: {rows})")
        running = self.place.running()
        if running:
            # Nothing may be written between the copy and the comparison: the server stops for it, since the maintenance
            # notice alone leaves the games already in writing.
            self.place.say("Stopping the server for the move")
            self.place.stop()
        moved = False
        path = self.place.on_this_pc(t.get("path", "")) if t.get("dialect") == "sqlite" else None
        aside = None
        kept = None
        try:
            if path and os.path.exists(path):
                # A file there already (the data from before an earlier move) is kept aside, never written over.
                aside = path + ".before-move-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                for suffix in ("", "-wal", "-shm", "-journal"):
                    if os.path.exists(path + suffix):
                        os.replace(path + suffix, aside + suffix)
            self.place.say("Preparing the new database")
            code, said = self.place.migrate(env, ["--migrate-only"])
            if code != 0:
                stopped("the new database could not be prepared: " + (last_words(said) or f"exit {code}"))
            if other and replace:
                # The data another server keeps there, beside this server's backups before anything of it goes: read once
                # it is at this release's schema (an older one upgraded as its own start would), as every backup.
                self.place.say("Backing up the data there")
                kept, why = self.backup_target(env)
                if why:
                    stopped(why)
            self.place.say("Copying the data and comparing the two databases")
            copied = self.runner.run("copy", self.place.environ(), env, self.place.work())
            if not copied.get("ok"):
                if copied.get("why") == "differ":
                    stopped(f"after the copy the two databases do not hold the same ({copied.get('table')})")
                stopped(why_words(copied.get("why"), copied.get("detail", ""), where_of(t)))
            self.place.ok(f"{number(sum(copied.get('rows', {}).values()))} rows copied; the two databases hold the same")
            if typed:
                # The password typed or given for it, kept apart from .env, which names its file.
                updates["DATABASE_PASSWORD_FILE"] = self.keep_typed(typed)
            # The switch: the new database in .env, every password of the old one out.
            self.place.save({k: v for k, v in updates.items() if v is not None},
                            drop=PASSWORD_KEYS + tuple(k for k, v in updates.items() if v is None))
            moved = True
        finally:
            if not moved and aside:
                # Nothing moved: the file kept aside is the one there again, the new one made for the move gone.
                for suffix in ("", "-wal", "-shm", "-journal"):
                    if os.path.exists(path + suffix):
                        os.remove(path + suffix)
                    if os.path.exists(aside + suffix):
                        os.replace(aside + suffix, path + suffix)
            if running:
                # Up again on the new database, or on the old one when the move stopped.
                self.place.say("Starting the server again" + (" on the new database" if moved else ""))
                self.place.start()
        if aside:
            self.place.say(f"The file that was there is kept as {aside}.")
        if kept:
            self.place.say(f"The data that was there is in the backup {kept}.")
        if report.get("not_utf8"):
            self.place.say(f"{report['not_utf8']} texts that were not UTF-8 were stored as UTF-8.")
        self.place.ok(f"The server now keeps its data in {to}. The data in {was} stays as it was.")
        return 0

    def backup_target(self, env):
        """The data another server keeps in the database env names, in a backup beside this server's (data/backups,
        opendmtq-server-backup-<time>-before-replace.tar.gz: that database's snapshot, which a restore takes as any
        backup), before a move replaces it. Returns (its path on this PC, None), or (None, why it could not be made)."""
        import tarfile
        there, here = self.place.scratch(f".replaced-{os.getpid()}.db3")
        try:
            out = self.runner.run("snapshot", env, there)
            if not out.get("ok"):
                return None, "the data there could not be backed up: " + why_words(out.get("why"), out.get("detail", ""),
                                                                                    where_of(out))
            # Named as holding another server's data (backup.OTHER_SERVER): never taken for this server's own newest.
            from .backup import OTHER_SERVER
            folder = os.path.dirname(here)
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            path = os.path.join(folder, f"opendmtq-server-backup-{stamp}{OTHER_SERVER}.tar.gz")
            n = 1
            while os.path.exists(path):
                # Two in one second never write over each other.
                n += 1
                path = os.path.join(folder, f"opendmtq-server-backup-{stamp}{OTHER_SERVER}-{n}.tar.gz")
            # Whole or not at all, readable by its owner alone (a backup holds every player's data).
            partial = path + ".part"
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "wb") as f, tarfile.open(fileobj=f, mode="w:gz") as tar:
                    tar.add(here, arcname="dmtq.db3")
            except (OSError, tarfile.TarError) as e:
                if os.path.exists(partial):
                    os.remove(partial)
                return None, f"the data there could not be backed up: {e.strerror or e}"
            os.replace(partial, path)
            return path, None
        finally:
            # The snapshot of the step's own, whatever happened.
            for suffix in ("", "-wal", "-shm", "-journal"):
                if os.path.exists(here + suffix):
                    os.remove(here + suffix)

    def use_there(self, env, updates, typed, t, to, was):
        """Another server's data, taken as it is by a server with nothing of its own (--use-data): that database brought
        to this release's schema now (an older one upgraded as every start does: a problem shows now, not at the start),
        and .env naming it; nothing copied, the data in the old one as it was."""
        self.place.say("Preparing the new database")
        code, said = self.place.migrate(env, ["--migrate-only"])
        if code != 0:
            self.place.die("Nothing changed: the new database could not be prepared: " + (last_words(said) or f"exit {code}"))
        # Where the other server ran is no place of this one's: its address records go, so that this server's first start
        # there notes no move from that server's address (data/move.py forget_place).
        forgot = self.runner.run("forget-place", env)
        if not forgot.get("ok"):
            self.place.die("Nothing changed: the new database could not be prepared: "
                           + why_words(forgot.get("why"), forgot.get("detail", ""), where_of(forgot)))
        if typed:
            updates["DATABASE_PASSWORD_FILE"] = self.keep_typed(typed)
        self.place.save({k: v for k, v in updates.items() if v is not None},
                        drop=PASSWORD_KEYS + tuple(k for k, v in updates.items() if v is None))
        holds = t.get("holds") or {}
        self.place.ok(f"The server now uses the data in {to}: {counted(holds.get('players', 0), 'player', 'players')}, "
                      f"{counted(holds.get('plays', 0), 'play', 'plays')}. The data in {was} stays as it was.")
        self.place.restart()
        return 0

    def choose(self, env, updates, typed, t, to):
        """A move on a server with no data yet, to a database that holds none of another server's: the new database
        prepared now (a problem shows now, not at the first start), and .env naming it; nothing to copy."""
        self.place.say("Preparing the new database")
        code, said = self.place.migrate(env, ["--migrate-only"])
        if code != 0:
            self.place.die("Nothing changed: the new database could not be prepared: " + (last_words(said) or f"exit {code}"))
        if typed:
            updates["DATABASE_PASSWORD_FILE"] = self.keep_typed(typed)
        self.place.save({k: v for k, v in updates.items() if v is not None},
                        drop=PASSWORD_KEYS + tuple(k for k, v in updates.items() if v is None))
        self.place.ok(f"The server keeps its data in {to}.")
        self.place.restart()
        return 0

    def set(self, url, password_file=None, new_address=False):
        """./opendmtq db set URL: the server's own database reached another way (another password, encryption, authority,
        client certificate or time limits, another name for its server): tested first, then written to .env, and a running
        server started again. new_address: the database server has a new address, and the one in .env does not answer: the
        database named is taken for the server's own on the owner's word, as nothing in it tells it from an earlier copy of
        the data (a move leaves one); what it holds is said first, without the word, and again with it."""
        fixed = self.fixed_by_environment(DATABASE_KEYS)
        if fixed:
            self.place.die(f"{fixed} is set in the environment, which .env does not change; change it there")
        # SQLite's own file has nothing to reach another way: going back there is a move.
        if sqlite_alone(url):
            self.place.die(f"sqlite: is this install's own file: {self.place.cli} db move sqlite: moves the data there")
        if self.place.unheard("DATABASE_URL"):
            self.place.die(f"{self.place.unheard('DATABASE_URL')}; nothing changed")
        self.files_check("DATABASE_URL", url, password_file)
        # The database as the server reaches it now (it may not answer: the new settings may be what it needs), and the
        # new settings' test, which must answer.
        source = self.runner.run("look", self.place.environ())
        env, updates, typed = self.target(url, password_file)
        # New settings for the database the server runs on: its worker's lease there is its own (another database is
        # refused right after).
        t = self.runner.run("test", env, source.get("db_id"), source, self.own_address(), self.place.environ(), True)
        if not t.get("ok"):
            self.place.die("Nothing changed: with these settings the database cannot be used: "
                           f"{why_words(t.get('why'), t.get('detail', ''), where_of(t))}")
        # The same database: by its names, or by another name for it (here).
        known = same_database(t, source) or t.get("here")
        holds = t.get("holds") or {}
        held = (f"{counted(holds.get('players', 0), 'player', 'players')}, {counted(holds.get('plays', 0), 'play', 'plays')}"
                if any(holds.values()) else "")
        if not known and source.get("state") == "down" and held:
            # The one in .env does not answer, and a server's data is at the other address.
            if not new_address:
                self.place.die(f"Nothing changed: the database in .env does not answer, and {where_shown(t)} holds a server's "
                               f"data ({held}). Where that is the same database at a new address: {self.place.cli} db set "
                               f"{url} --new-address")
            known = True
        if not known:
            self.place.die(f"{where_shown(t)} is another database than the server's: {self.place.cli} db move {url} "
                           "moves the data there")
        if typed:
            updates["DATABASE_PASSWORD_FILE"] = self.keep_typed(typed)
        # The new address and its password's source in .env, every other password line out (each beats the URL's own).
        self.place.save({k: v for k, v in updates.items() if v is not None}, drop=PASSWORD_KEYS)
        self.place.ok(f"The server reaches {t.get('shown')} with the new settings (encryption: "
                      f"{TLS_WORDS.get(t.get('tls'), t.get('tls', '')).lower()}).")
        if new_address and held:
            self.place.say(f"It holds {held}.")
        self.place.restart()
        return 0

    def migrate(self):
        """./opendmtq db migrate: the database brought to this release's schema (the migrations, under their lock)."""
        before_start(self.place)
        code, said = self.place.migrate(self.place.environ(), ["--migrate-only"])
        # What the runner did, version by version, in its own lines (without its program's name in front).
        for line in (said or "").splitlines():
            if line.strip():
                self.place.say(line.strip().removeprefix("opendmtq: "))
        # 4: a newer release's database, which this one leaves as it is (setup-db.php's exits).
        if code == 4:
            self.place.die("This database was prepared by a newer OpenDMTQ: start that release or a newer one on it")
        if code != 0:
            self.place.die("the database could not be prepared" + (f": {last_words(said)}" if last_words(said) else ""))
        # The version it is at now, as the database itself says it.
        look = self.runner.run("look", self.place.environ())
        self.place.ok(f"the database is at this release's schema (version {look.get('schema')})")
        return 0

    def dump(self, path):
        """./opendmtq db dump FILE: the canonical dump, into FILE on this PC."""
        # Written by the step beside the backups (where a container can write too), then moved where it was asked for.
        there, here = self.place.scratch(f".dump-{os.getpid()}.jsonl")
        try:
            out = self.runner.run("dump", self.place.environ(), there)
            if out.get("why") == "old_schema":
                self.place.die(old_schema_words(self.place.cli))
            if not out.get("ok"):
                self.place.die(f"no dump: {why_words(out.get('why'), out.get('detail', ''))}")
            # From where the step wrote it to where it was asked for.
            if os.path.abspath(here) != os.path.abspath(path):
                shutil.move(here, path)
        finally:
            # Nothing of the step's own left beside the backups, whatever happened.
            if os.path.abspath(here) != os.path.abspath(path) and os.path.exists(here):
                os.remove(here)
        self.place.ok(f"{number(out['lines'])} lines in {path}")
        return 0

    # ---------------------------------------------------------------------------------------- cache

    def cache_environ(self, url=None, password_file=None):
        """The cache's environment as the steps see it (the server's own: the process's over .env; or url's with its
        password), and .env's lines for url."""
        if url is None:
            values = self.place.values()
            env = {k: (os.environ.get(k) or values.get(k, "")) for k in CACHE_KEYS}
            return self.place.for_steps({k: v for k, v in env.items() if v}), {}
        self.files_check("CACHE_URL", url)
        env = {"CACHE_URL": self.place.url_for_steps(url)}
        updates = {"CACHE_URL": url}
        if password_file:
            password = read_secret(password_file)
            if password is None:
                self.place.die(f"cannot read the password's file {password_file}")
            # The steps get the password itself; cache use keeps it in data/secrets, which .env names (as the
            # database's).
            env["CACHE_PASSWORD"] = password
        return env, updates

    @staticmethod
    def cache_why(answer):
        """A cache's failure in the Cache group's words (the database's for the reasons both have: refused, name,
        timeout, login, certificate and the client certificate's), else what the store or the client said."""
        where = {"address": f"{answer.get('host', '')}:{answer.get('port', '')}", "host": answer.get("host", ""),
                 "seconds": CACHE_CONNECT_SECONDS}
        own = {"none": "no cache is set", "redis": "the program this PC needs to reach the cache is not installed",
               "permission": "the account may not do that (its ACL)"}
        why = answer.get("why")
        return own.get(why) or why_words(why, answer.get("detail", ""), where)

    def no_cache_layer(self, answer):
        """Stops for tools that have no cache (an image older than this command line)."""
        if answer.get("why") == "no_cache_layer":
            self.place.die("these tools have no cache: bring OpenDMTQ up to date")

    def cache_show(self):
        """./opendmtq cache: none, or the store, its state and its figures."""
        look = self.runner.run("cache-look", self.cache_environ()[0])
        self.no_cache_layer(look)
        if not look.get("ok"):
            # A CACHE_URL that names nothing usable: the cache is set, and down.
            self.place.rows([("Cache", (f"Cannot use it: {look.get('detail') or look.get('why')}", "bad")),
                             ("Set in", self.source_of("CACHE_URL"))])
            return 1
        if look.get("kind") == "none":
            self.place.rows([("Cache", "Not used"), ("Set in", self.source_of("CACHE_URL"))])
            return 0
        test = look.get("test") or {}
        rows = [("Cache", f"{str(test.get('server', '')).capitalize()} {test.get('version', '')}".strip() or "Redis protocol"),
                ("Where", look.get("shown", "")), ("Key prefix", look.get("prefix", "")),
                ("Database number", str(look.get("db", 0))),
                ("Encryption", TLS_WORDS.get(look.get("tls"), look.get("tls", "")))]
        if look.get("ca"):
            rows.append(("Authority", certificate_words(look["ca"])))
        if look.get("cert"):
            rows.append(("Client certificate", certificate_words(look["cert"])))
        if test.get("ok"):
            rows.append(("State", ("Connected", "ok")))
            info = look.get("info") or {}
            if info.get("memory") is not None:
                memory = size_words(info["memory"])
                rows.append(("Memory", f"{memory} of {size_words(info['max_memory'])}" if info.get("max_memory")
                             else memory))
            if info.get("keys") is not None:
                rows.append(("Keys", number(info["keys"])))
        else:
            rows.append(("State", (f"Cannot connect: {self.cache_why(dict(test, host=look.get('host'), port=look.get('port')))}. "
                                   "The server works without it.", "warn")))
        rows.append(("Set in", self.source_of("CACHE_URL")))
        self.place.rows(rows)
        return 0

    def cache_test(self, url=None, password_file=None):
        """./opendmtq cache test [URL]: the store answers (the server's own without a URL)."""
        t = self.runner.run("cache-test", self.cache_environ(url, password_file)[0])
        self.no_cache_layer(t)
        if not t.get("ok"):
            self.place.die(f"The cache did not answer: {self.cache_why(t)}")
        self.place.ok(f"The cache answered in {t.get('ms')} ms: {str(t.get('server', '')).capitalize()} "
                      f"{t.get('version', '')}.")
        return 0

    def cache_use(self, url, password_file=None):
        """./opendmtq cache use URL: tested, then in .env, and a running server started again with it."""
        fixed = self.fixed_by_environment(CACHE_KEYS)
        if fixed:
            self.place.die(f"{fixed} is set in the environment, which .env does not change; set the cache there")
        if self.place.unheard("CACHE_URL"):
            self.place.die(f"{self.place.unheard('CACHE_URL')}; nothing changed")
        env, updates = self.cache_environ(url, password_file)
        t = self.runner.run("cache-test", env)
        self.no_cache_layer(t)
        if not t.get("ok"):
            self.place.die(f"Nothing changed: the cache did not answer: {self.cache_why(t)}")
        if password_file:
            # Kept in data/secrets, which .env names: it comes with data/ and .env to another PC.
            updates["CACHE_PASSWORD_FILE"] = self.keep_typed(env["CACHE_PASSWORD"], TYPED_CACHE_PASSWORD)
        self.place.save(updates, drop=CACHE_PASSWORD_KEYS)
        self.place.ok(f"The server now uses the cache at {t.get('shown')}.")
        self.place.restart()
        return 0

    def cache_off(self):
        """./opendmtq cache off: no cache from now on."""
        fixed = self.fixed_by_environment(CACHE_KEYS)
        if fixed:
            self.place.die(f"{fixed} is set in the environment, which .env does not change; take it out there")
        if not self.place.values().get("CACHE_URL"):
            self.place.ok("The server uses no cache.")
            return 0
        self.place.save({}, drop=("CACHE_URL",) + CACHE_PASSWORD_KEYS)
        self.place.ok("The server no longer uses a cache.")
        self.place.restart()
        return 0

    def cache_empty(self):
        """./opendmtq cache empty: every key under the server's prefix gone; nothing is lost."""
        out = self.runner.run("cache-empty", self.cache_environ()[0])
        self.no_cache_layer(out)
        if not out.get("ok"):
            self.place.die(f"The cache was not emptied: {self.cache_why(out)}")
        self.place.ok(f"The cache is empty. {number(out['keys'])} keys went.")
        return 0

    # ---------------------------------------------------------------------------------------- settings

    def registry(self):
        """The settings' registry, or stop with why it cannot be read."""
        registry = self.runner.run("registry")
        if not registry.get("ok"):
            self.place.die(f"the settings cannot be read: {registry.get('detail') or registry.get('why')}")
        return registry["settings"]

    def settings_show(self):
        """./opendmtq settings: every setting of the registry, its value (a secret as set or not) and where it comes
        from."""
        settings = self.registry()
        values = self.place.values()
        behaviour = [s["key"] for s in settings if s.get("kind") == "behaviour"]
        kept = self.runner.run("kept-settings", self.place.environ(), behaviour)
        kept = kept.get("kept", {}) if kept.get("ok") else {}
        rows = []
        for s in settings:
            key = s["key"]
            value = os.environ.get(key) or values.get(key) or ""
            where = self.source_of(key, values)
            if not value and key in kept:
                # Kept by the pages (or settings set) in the database.
                value, where = kept[key], "these pages"
            if s.get("secret"):
                shown = "set" if value else "not set"
            elif key in ("DATABASE_URL", "CACHE_URL") and value:
                # The address, never a password in it.
                shown = re.sub(r"(://[^:@/]*):[^@]*@", r"\1@", value)
            else:
                shown = value or s.get("default") or ""
            rows.append((key, f"{shown or '(none)'}  ({where})"))
        self.place.rows(rows)
        return 0

    def setting_change(self, name, value):
        """./opendmtq settings set NAME VALUE (value None: settings unset NAME): a behaviour setting kept where the pages
        keep it (the database), unless the environment or .env sets it; the connection settings have their own
        commands."""
        entry = next((s for s in self.registry() if s["key"] == name.upper()), None)
        if entry is None:
            self.place.die(f"no setting is called {name}; {self.place.cli} settings lists them")
        name = entry["key"]
        if entry.get("kind") != "behaviour":
            how = next((cmd for key, cmd in OWN_COMMANDS.items() if name == key or name.startswith(key + "_")), None)
            self.place.die(f"{name} is a connection setting, kept in .env" +
                           (f": {self.place.cli} {how} changes it" if how else ""))
        where = self.source_of(name)
        if where != "Default":
            # In a sentence the environment is named as one: the short word is the card's column.
            place = "the environment" if where == "Environment" else where
            self.place.die(f"{name} is set in {place}, which counts over what these pages keep: change it there")
        if value is not None:
            value = value.strip().lower()
            if entry.get("choices") and value not in entry["choices"]:
                self.place.die(f"{name} takes {', '.join(entry['choices'])}")
        out = self.runner.run("keep-setting", self.place.environ(), name, value)
        if not out.get("ok"):
            self.place.die(f"{name} could not be kept: {why_words(out.get('why'), out.get('detail', ''))}")
        self.place.ok(f"{name} is back to its default, {entry.get('default')}" if value is None else f"{name} is {value} now")
        return 0

    # ---------------------------------------------------------------------------------------- metrics

    def metrics(self, token_file=None):
        """./opendmtq metrics: the figures as Prometheus reads them, from this PC, and a scrape for it."""
        token = read_secret(token_file) if token_file else None
        if token_file and token is None:
            self.place.die(f"cannot read the token's file {token_file}")
        status, body = self.place.fetch("/opendmtq/metrics", token)
        if status == 404:
            self.place.die(f"the figures are off: {self.place.cli} settings set METRICS on turns them on")
        if status in (401, 403):
            self.place.die("the figures answer only with an API token that reads figures (METRICS_FROM=token): "
                           f"{self.place.cli} metrics --token-file FILE")
        if status != 200:
            self.place.die("the server did not answer: is it running?")
        self.place.say(body.rstrip("\n"))
        self.place.say("")
        # The scrape for Prometheus' configuration, at the address phones use (mon.scrape).
        self.place.say("Scrape example:")
        self.place.say(f"  - job_name: opendmtq\n    metrics_path: /opendmtq/metrics\n    static_configs:\n"
                       f"      - targets: [\"{self.place.address()}\"]")
        return 0


# ------------------------------------------------------------------------------------------------ the command line

def add_commands(sub, run):
    """db, cache, settings and metrics on an argparse sub-parser list; run(name, args) runs one (each command line
    gives its own, with its place and runner). Returns the db and cache commands' own sub-parser lists, for a command
    line's own additions (Docker Compose's db use)."""
    p = sub.add_parser("db", help="the server's database: its state, a test, a move to another, the migrations")
    dsub = p.add_subparsers(dest="db_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("db-show", a))
    t = dsub.add_parser("test", help="whether a database answers and could take this server's data (the server's own "
                                     "without an address)")
    t.add_argument("url", nargs="?", help="mysql://user@host:3306/name, mariadb://, postgres://, or sqlite:")
    t.add_argument("--password-file", metavar="FILE", help="a file whose first line is the password")
    t.set_defaults(fn=lambda a: run("db-test", a))
    m = dsub.add_parser("move", help="copy the server's data to another database, check both, start the server on it")
    m.add_argument("url", help="the new database: mysql://user@host:3306/name, mariadb://, postgres://, or sqlite: "
                               "(back to this PC's file)")
    m.add_argument("--password-file", metavar="FILE", help="a file whose first line is the password")
    m.add_argument("--replace", action="store_true", help="replace another OpenDMTQ server's data there with this server's "
                                                        "(a backup of it made first)")
    m.add_argument("--use-data", action="store_true", help="use another OpenDMTQ server's data there as it is (a server "
                                                         "with no players, plays, accounts or webhooks of its own)")
    m.set_defaults(fn=lambda a: run("db-move", a))
    s = dsub.add_parser("set", help="reach the server's own database another way: password, encryption, its "
                                    "certificates, time limits, its address")
    s.add_argument("url", help="the same database's address with its new options (?tls=verify&ca=..., cert=, key=)")
    s.add_argument("--password-file", metavar="FILE", help="a file whose first line is the password")
    s.add_argument("--new-address", action="store_true", help="the database server has a new address, and the one in .env "
                                                             "does not answer")
    s.set_defaults(fn=lambda a: run("db-set", a))
    dsub.add_parser("migrate", help="bring the database to this release's schema").set_defaults(
        fn=lambda a: run("db-migrate", a))
    d = dsub.add_parser("dump", help="every table, one JSON line a row, in a file (for support)")
    d.add_argument("file")
    d.set_defaults(fn=lambda a: run("db-dump", a))

    p = sub.add_parser("cache", help="the server's cache: its state, a test, using one, none, emptying it")
    csub = p.add_subparsers(dest="cache_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("cache-show", a))
    t = csub.add_parser("test", help="whether a cache answers (the server's own without an address)")
    t.add_argument("url", nargs="?", help="redis://[user@]host:6379/0, or rediss:// for TLS")
    t.add_argument("--password-file", metavar="FILE", help="a file whose first line is the password")
    t.set_defaults(fn=lambda a: run("cache-test", a))
    u = csub.add_parser("use", help="use this cache (tested first; the server starts again)")
    u.add_argument("url", help="redis://[user@]host:6379/0?prefix=opendmtq:, or rediss:// for TLS")
    u.add_argument("--password-file", metavar="FILE", help="a file whose first line is the password")
    u.set_defaults(fn=lambda a: run("cache-use", a))
    csub.add_parser("off", help="use no cache (the server starts again)").set_defaults(fn=lambda a: run("cache-off", a))
    csub.add_parser("empty", help="empty the cache: nothing is lost").set_defaults(fn=lambda a: run("cache-empty", a))

    p = sub.add_parser("settings", help="every server setting, its value and where it comes from; set or unset one")
    ssub = p.add_subparsers(dest="settings_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("settings-show", a))
    s = ssub.add_parser("set", help="keep a setting: METRICS, METRICS_FROM, LOG_FORMAT or LOG_LEVEL")
    s.add_argument("name")
    s.add_argument("value")
    s.set_defaults(fn=lambda a: run("settings-set", a))
    s = ssub.add_parser("unset", help="a setting back to its default")
    s.add_argument("name")
    s.set_defaults(fn=lambda a: run("settings-unset", a))

    p = sub.add_parser("metrics", help="the server's figures, as Prometheus reads them, and a scrape for it")
    p.add_argument("--token-file", metavar="FILE", help="a file holding an API token that reads figures")
    p.set_defaults(fn=lambda a: run("metrics", a))
    return {"db": dsub, "cache": csub}


def dispatch(commands, name, args):
    """Runs the command name (add_commands' names) on a Commands; its exit status."""
    table = {
        "db-show": lambda: commands.show(),
        "db-test": lambda: commands.test(args.url, args.password_file),
        "db-move": lambda: commands.move(args.url, args.password_file, args.replace, getattr(args, "use_data", False)),
        "db-set": lambda: commands.set(args.url, args.password_file, getattr(args, "new_address", False)),
        "db-migrate": lambda: commands.migrate(),
        "db-dump": lambda: commands.dump(args.file),
        "cache-show": lambda: commands.cache_show(),
        "cache-test": lambda: commands.cache_test(args.url, args.password_file),
        "cache-use": lambda: commands.cache_use(args.url, args.password_file),
        "cache-off": lambda: commands.cache_off(),
        "cache-empty": lambda: commands.cache_empty(),
        "settings-show": lambda: commands.settings_show(),
        "settings-set": lambda: commands.setting_change(args.name, args.value),
        "settings-unset": lambda: commands.setting_change(args.name, None),
        "metrics": lambda: commands.metrics(args.token_file),
    }
    return table[name]()


if __name__ == "__main__":
    sys.exit(main())
