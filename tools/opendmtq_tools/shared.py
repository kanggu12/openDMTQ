"""What the server's parts share through its database instead of files beside it, for the admin pages, the
worker, the app builder and the songs' changes alike, on every backend: one named value a row (ServerState), the
server's own secrets (ServerKey), one holder at a time of a named piece of work (Lease), a value a form's next page shows
once (ShownOnce) and the refused sign-ins the throttles count (SignInTry). Standard library and the data layer only: the
builder and the worker use it without the admin pages' Flask.

    value(db, name), put_value(db, name, value), drop_value(db, name)     ServerState, its values as JSON
    secret(db, name, make)                                                ServerKey, made once by whoever comes first
    take_lease(db, name, seconds), give_back(db, name), lease_holder()    Lease, by this process (HOLDER)
    keep_once(db, kind, value), take_once(db, kind, token)                ShownOnce, by the SHA-256 of a token
    tries(db, door, address, window), note_try(db, door, address)         SignInTry
    database()                                                            a handle on the server's database for a with block
"""

import contextlib
import hashlib
import json
import os
import secrets
import socket
import time

from .data import db as dbm
from .data import settings as db_settings

# Who holds a lease taken by this process: the machine's name, the process and a random part made at its start, so that a
# process started again with the same number (a container's first process is always 1) is never taken for the one before
# it, whose leases then run out as a stopped holder's do. At most 191 characters (Lease.holder's key length).
HOLDER = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"[:191]

# How long a value a form's next page shows waits for that page (seconds): ten minutes, as it did in memory.
ONCE_LIFE = 600

# The admin pages' own way to the database (admin/core.py db(), which follows the settings their tests change): a
# function giving a handle for a with block. None in a process without the admin pages (the builder, the worker on its
# own, the command line's tools), which open one from their environment.
opener = None


def database():
    """A handle on the server's database for a with block: the admin pages' (opener) when they run in this process, else
    one opened from this process's environment (DATABASE_URL and the rest, else the SQLite file OPENDMTQ_DB names) and
    closed at the block's end."""
    if opener is not None:
        return opener()
    # A tool's connection: no time limit on one statement (its caller is no request).
    return contextlib.closing(dbm.connect(db_settings.from_environment().for_tool(), "tools", timed=False))


# ------------------------------------------------------------------------------------------------ ServerState

def value(db, name, default=None):
    """The value kept under name (decoded from its JSON), or default when there is none or it is no JSON (a row written
    by hand)."""
    raw = db.value("SELECT value FROM ServerState WHERE name = ?", (name,))
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def values(db, names):
    """The values kept under each of names, by name (decoded; a name without a row, or with no JSON, is left out): one
    statement for the admin pages' settings, read on every page."""
    marks = ", ".join("?" for _ in names)
    out = {}
    for name, raw in db.rows(f"SELECT name, value FROM ServerState WHERE name IN ({marks})", tuple(names)):
        try:
            out[name] = json.loads(raw)
        except ValueError:
            continue
    return out


def put_value(db, name, kept):
    """Keeps kept (anything JSON takes) under name, in place of what was there, with the moment it changed. One statement:
    two writers at once leave one of the two values whole, never a mix."""
    text = json.dumps(kept, ensure_ascii=False, separators=(",", ":"))
    db.execute("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, ?) "
               "ON CONFLICT (name) DO UPDATE SET value = excluded.value, changed_at = excluded.changed_at",
               (name, text, int(time.time())))


# The API tokens that were ended on this server, a row each by the token's id: what a backup brings back of them stays ended, also on a
# server with nothing else of its own (data/move.py put_tokens()). Kept through a deletion of the players and a restore, as the rest of
# ServerState.
TOKEN_ENDED = "token_ended:"


def end_tokens(db, ids):
    """API tokens ended for good, in the caller's transaction."""
    for one in ids:
        db.execute("DELETE FROM ApiToken WHERE id = ?", (one,))
        put_value(db, TOKEN_ENDED + one, 1)


def end_tokens_of(db, account):
    """Those an account made, as end_tokens()."""
    end_tokens(db, [r[0] for r in db.rows("SELECT id FROM ApiToken WHERE owner = 0 AND admin = ?", (account,))])


def drop_value(db, name):
    """No value under name any more: True when there was one (its row gone by this call, not by another's)."""
    db.execute("DELETE FROM ServerState WHERE name = ?", (name,))
    return db.changes() > 0


# ------------------------------------------------------------------------------------------------ ServerKey

def secret(db, name, make):
    """The server's secret under name: made by make() and kept when there is none yet, else the one kept. Every process
    and replica that asks at the same moment gets the same one: the first insert wins, and every caller reads back the
    winner's."""
    kept = db.value("SELECT secret FROM ServerKey WHERE name = ?", (name,))
    if kept is not None:
        return kept
    # Insert-if-absent: of two made at once, one stays; then whatever stayed is read back.
    db.execute("INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (?, ?, ?)", (name, make(), int(time.time())))
    return db.value("SELECT secret FROM ServerKey WHERE name = ?", (name,))


def secret_or_none(db, name):
    """The secret under name, or None while none was made."""
    return db.value("SELECT secret FROM ServerKey WHERE name = ?", (name,))


def put_secret(db, name, kept):
    """The secret under name made kept (the owner's account for the site, written again when .env's password changed)."""
    db.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES (?, ?, ?) "
               "ON CONFLICT (name) DO UPDATE SET secret = excluded.secret, made_at = excluded.made_at",
               (name, kept, int(time.time())))


def drop_secret(db, name):
    """No secret under name any more (the owner's account for the site, once .env has no password): True when there was
    one."""
    db.execute("DELETE FROM ServerKey WHERE name = ?", (name,))
    return db.changes() > 0


# ------------------------------------------------------------------------------------------------ Lease

def take_lease(db, name, seconds, note="", holder=None):
    """Takes the lease name for seconds from now, or renews it when this process holds it already: True when it is this
    process's now, False while another holds it (until it gives it back or its time runs out, as a stopped holder's
    does). Two statements, each one atomic: the row made where there is none; else taken over only when it ran out or is
    this holder's, the condition read again after any wait for the row's lock (READ COMMITTED on every backend, SQLite's
    one writer), so that of two takers at once one gets it."""
    holder = holder or HOLDER
    now = int(time.time())
    until = now + int(seconds)
    db.execute("INSERT OR IGNORE INTO Lease (name, holder, until, note) VALUES (?, ?, ?, ?)", (name, holder, until, note))
    if db.changes() == 1:
        return True
    db.execute("UPDATE Lease SET holder = ?, until = ?, note = ? WHERE name = ? AND (until < ? OR holder = ?)",
               (holder, until, note, name, now, holder))
    return db.changes() == 1


def give_back(db, name, holder=None):
    """Gives the lease name back, when this process holds it: the next taker need not wait for its time to run out."""
    db.execute("DELETE FROM Lease WHERE name = ? AND holder = ?", (name, holder or HOLDER))
    return db.changes() > 0


def lease_holder(db, name):
    """(holder, until, note) of the lease name while it is held, else None (none, or its time ran out)."""
    row = db.row("SELECT holder, until, note FROM Lease WHERE name = ? AND until >= ?", (name, int(time.time())))
    return (row[0], row[1], row[2]) if row else None


def mine(db, name):
    """True while this process holds the lease name."""
    held = lease_holder(db, name)
    return bool(held) and held[0] == HOLDER


# ------------------------------------------------------------------------------------------------ ShownOnce

def token_hash(token):
    """What the table keeps of a token: its SHA-256, so that the token, which only the browser's session holds, is
    written nowhere."""
    return hashlib.sha256(str(token).encode("utf-8", "replace")).hexdigest()


def keep_once(db, kind, kept, life=ONCE_LIFE, hashed=""):
    """Keeps kept (JSON) for one later look of the same kind: the token that finds it, which the caller hands on (the
    session's cookie keeps it). hashed: the hash of a token that was handed on before there was anything to keep ("" is
    given back then). Anything of every kind whose time ran out goes on the way."""
    now = int(time.time())
    db.execute("DELETE FROM ShownOnce WHERE expires < ?", (now,))
    token = "" if hashed else secrets.token_urlsafe(16)
    db.execute("INSERT INTO ShownOnce (token_hash, kind, value, expires) VALUES (?, ?, ?, ?)",
               (hashed or token_hash(token), kind, json.dumps(kept, ensure_ascii=False), now + int(life)))
    return token


def look_once(db, kind, token):
    """What keep_once kept under token for kind, left where it is for take_once(): None as that says it."""
    row = db.row("SELECT value FROM ShownOnce WHERE token_hash = ? AND kind = ? AND expires >= ?",
                 (token_hash(token), kind, int(time.time()))) if token else None
    try:
        return json.loads(row[0]) if row is not None else None
    except ValueError:
        return None


def take_once(db, kind, token):
    """What keep_once kept under token for kind, once: its row goes with this look, and of two looks at the same moment
    (two replicas) only the one whose delete took the row gets it. None for no token, another kind, a value taken already
    or one whose time ran out."""
    if not token:
        return None
    hashed = token_hash(token)
    row = db.row("SELECT value, expires FROM ShownOnce WHERE token_hash = ? AND kind = ?", (hashed, kind))
    if row is None:
        return None
    db.execute("DELETE FROM ShownOnce WHERE token_hash = ?", (hashed,))
    # Taken by another look meanwhile: not this one's.
    if db.changes() != 1 or row[1] < time.time():
        return None
    try:
        return json.loads(row[0])
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ SignInTry

def tries(db, door, address=None, window=600):
    """The refused sign-ins at door in the last window seconds: from address alone, or from everywhere (address None)."""
    since = int(time.time()) - int(window)
    if address is None:
        return int(db.value("SELECT COUNT(*) FROM SignInTry WHERE door = ? AND at > ?", (door, since), 0) or 0)
    return int(db.value("SELECT COUNT(*) FROM SignInTry WHERE door = ? AND address = ? AND at > ?",
                        (door, str(address)[:64], since), 0) or 0)


def note_try(db, door, address, attempt="", at_admin=1, window=600):
    """A refused sign-in at door from address (cut to the column's 64 characters), and the door's tries older than the
    window gone (they count for nothing any more). attempt: what was tried, where the door keeps it; at_admin: 1 for a try
    at an account with admin rights (every try of the admin pages' door). One transaction under the door's own guard
    (sign-in-try:<door>, as the site's door takes sign-in-try:site): two refusals at once both count."""
    now = int(time.time())

    def work(tx):
        """The door's old tries gone and this one kept, together."""
        tx.execute("DELETE FROM SignInTry WHERE door = ? AND at <= ?", (door, now - int(window)))
        tx.execute("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES (?, ?, ?, ?, ?)",
                   (door, str(address)[:64], str(attempt)[:64], int(at_admin), now))

    db.write("sign-in-try:" + door, work)
