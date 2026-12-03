"""Who may come in: the sign-in with an ID and a password (the owner's from .env, or an account with admin rights), the
accounts' passwords, the CSRF token on every form and the throttle on failed sign-ins."""

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import abort, flash, g, redirect, render_template, request, session, url_for

from .. import metrics, owner, shared
from ..signin import handoff, providers
from . import core
from .core import DB_ERRORS, Refused, app, BASE, changed, db, same_text, t, tp

# The site's accounts (SiteUser): the only way into the public site's pages and, with admin rights, into these. Made on
# the Accounts page and nowhere else: nobody makes their own. The portal reads the same table (server/portal/lib.php:
# site_check, site_user), so a password is kept as PBKDF2-SHA256, which PHP checks with what it has built in. The table
# is the schema's (server/schema/schema.json), made by the migrations before any part of the server starts; guid is the
# game player the account is, as the owner linked them on the Accounts page (NULL: not linked).
# Rounds of a password's hash: slow enough to make guessing the passwords of a stolen database costly, quick enough for
# a sign-in (about a tenth of a second). The portal's SITE_ROUNDS is the same number.
ACCOUNT_ROUNDS = 120000

# An ID: Latin letters, digits and . _ -, which every phone's keyboard has and no address mangles.
ACCOUNT_NAME = re.compile(r"[A-Za-z0-9._-]{3,20}")

# Made passwords: letters and digits nobody confuses when reading them off a phone (no 0 and o, no 1, l and i).
ACCOUNT_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"
_failures = {}
_all_failures = []
_failures_lock = threading.Lock()

# Per address: five failures per ten minutes. Overall: thirty per ten minutes, after which every
# sign-in waits, so guessing stays slow even when all visitors look alike (behind Docker's proxy
# they can all appear as one address).
PER_IP, OVERALL, WINDOW = 5, 30, 600

_server_addresses = (0.0, set())


def server_addresses():
    """Addresses the game server reaches this service from: the host in SERVER_URL, looked up again
    after a minute (a re-created container gets a new one)."""
    global _server_addresses
    if time.time() - _server_addresses[0] > 60:
        host = urllib.parse.urlsplit(core.SERVER_URL).hostname or ""
        try:
            found = {info[4][0] for info in socket.getaddrinfo(host, None)}
        except OSError:
            found = set()
        _server_addresses = (time.time(), found)
    return _server_addresses[1]


_stack_gateway = (0.0, None)


def stack_gateway():
    """The gateway of this service's own network (its default route's, from the kernel's table), looked up again after a
    minute: in Docker Compose the stack network's, the address Docker Engine passes the server PC's own visits on from (the
    server takes them so too: server/entrypoint.sh LOCAL_FROM). None where the system has no such table (Windows, macOS)
    or no default route."""
    global _stack_gateway
    if time.time() - _stack_gateway[0] > 60:
        found = None
        try:
            with open("/proc/net/route", encoding="ascii") as f:
                for line in f.read().splitlines()[1:]:
                    fields = line.split()
                    # The default route (destination 0) through a gateway: its address in hexadecimal, its bytes in
                    # reverse order, as the entrypoint reads it.
                    if len(fields) > 2 and fields[1] == "00000000" and fields[2] != "00000000":
                        found = socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
                        break
        except (OSError, ValueError):
            found = None
        _stack_gateway = (time.time(), found)
    return _stack_gateway[1]


def client_ip():
    """The visitor's address. Through the game server, X-Real-IP: Apache sets it from the
    connection (the edge passes the visitor's address on) and overwrites whatever the client sent.
    On this service's own port the header is the client's own and is ignored."""
    sent = request.headers.get("X-Real-IP")
    if sent and request.remote_addr in server_addresses():
        return sent
    return request.remote_addr or "?"

# Sign-ins that are still valid: an id in each session cookie, with who signed in and when it runs out, in the server's
# database (AdminSession, the id's SHA-256 only: the id itself is in the browser's cookie alone), so that a restart, or a
# request another replica answers, signs nobody out, and signing out ends one everywhere at once, which a signed cookie
# alone cannot do (admin-sessions.json beside the database until 0.12.0, which the migrations copied in). Where the
# database cannot take a sign-in (a damaged one, which the owner signs in to restore), it is kept in this process's
# memory instead and lasts as long as this run, as a sign-in did before where the folder could not be written.
_sessions = {}
_sessions_lock = threading.Lock()

# The sign-ins this process found valid in the database, with when each runs out: while the database cannot be read (a
# file damaged under a signed-in owner, who goes on to restore a backup), a sign-in it found valid stays so, as one did
# before 0.12.0 where the sessions' file was apart from the damaged database. Signing out here ends it here too.
_seen = {}


def session_hash(sid):
    """What the table keeps of a sign-in's id: its SHA-256."""
    return hashlib.sha256(str(sid).encode("utf-8", "replace")).hexdigest()


def session_begin(who=""):
    """A new sign-in's id for who, kept as valid for as long as the session cookie lasts."""
    sid = secrets.token_urlsafe(24)
    now = time.time()
    until = int(now + core.app.permanent_session_lifetime.total_seconds())
    try:
        with db() as con:
            # The ones that ran out go on the way (a sign-in is rare; the daily maintenance clears the rest).
            con.execute("DELETE FROM AdminSession WHERE until < ?", (int(now),))
            con.execute("INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES (?, ?, ?, ?)",
                        (session_hash(sid), str(who)[:255], int(now), until))
        # Valid as made, for a database that cannot be read later in this run.
        with _sessions_lock:
            _seen[sid] = until
    except DB_ERRORS:
        # The database cannot keep it: this process does, for this run.
        with _sessions_lock:
            _sessions[sid] = until
    return sid


def session_end(sid):
    """Ends a sign-in for good (signing out), wherever it is kept."""
    with _sessions_lock:
        _sessions.pop(sid, None)
        _seen.pop(sid, None)
    if not sid:
        return
    try:
        with db() as con:
            con.execute("DELETE FROM AdminSession WHERE id_hash = ?", (session_hash(sid),))
    except DB_ERRORS:
        # Kept in memory alone, or a database away: its row (if any) is no longer valid once its cookie goes.
        pass


def session_until(sid):
    """When the sign-in sid runs out (a Unix time), or None when it was ended, ran out or was never made."""
    if not sid:
        return None
    with _sessions_lock:
        here = _sessions.get(sid)
    if here is not None:
        return here if here > time.time() else None
    try:
        with db() as con:
            until = con.value("SELECT until FROM AdminSession WHERE id_hash = ?", (session_hash(sid),))
    except DB_ERRORS:
        # The database cannot say: valid while this process found it so before and it has not run out.
        with _sessions_lock:
            seen = _seen.get(sid)
        return seen if seen is not None and seen > time.time() else None
    now = time.time()
    with _sessions_lock:
        if until is not None and until > now:
            # Remembered for a database that cannot be read later; the ones that ran out go on the way.
            for old in [k for k, v in _seen.items() if v <= now]:
                del _seen[old]
            _seen[sid] = until
        else:
            _seen.pop(sid, None)
    return until if until is not None and until > now else None


def known_sessions():
    """The sign-ins this process holds as valid (found so in the database, or kept in its memory where the database could
    not take them), as AdminSession's rows: for the restore of a damaged database, which can tell none of its own."""
    now = time.time()
    with _sessions_lock:
        found = {**_seen, **_sessions}
    return [{"id_hash": session_hash(sid), "who": "", "made_at": int(now), "until": int(until)}
            for sid, until in found.items() if until > now]


def _session_valid(sid):
    """True while the sign-in sid has not been ended and has not run out."""
    return session_until(sid) is not None


def owner_stamp():
    """What an owner's session keeps of the owner's password, so that a new one (the Server page's change) ends the owner's
    other sign-ins: a keyed hash of it, which the browser, which can read its cookie, cannot test guesses against without
    the key the cookie is signed with."""
    return hmac.new(core.app.secret_key, core.PASSWORD.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:20]


def _session_began(until=None):
    """When this browser's sign-in to these pages began: its end less the sessions' life (until: its end, when the caller
    has read it)."""
    until = session_until(session.get("sid")) if until is None else until
    return (until or 0) - core.app.permanent_session_lifetime.total_seconds()


def owner_signed_out_at():
    """The moment the owner pressed Sign out everywhere else on the site's MY PAGE (ServerKey owner_signed_out_at, which
    the site writes: the owner has no row in the accounts' table; owner-signed-out beside the database until 0.12.0), or
    None, also while the database cannot say."""
    try:
        with db() as con:
            at = shared.secret_or_none(con, "owner_signed_out_at")
    except DB_ERRORS:
        return None
    at = str(at or "").strip()
    return int(at) if at.isdigit() else None


def _owner_session_current(began):
    """True while an owner's session was made with the owner's password as it is now, and began after the owner's last Sign
    out everywhere else. One from before sessions kept the password's stamp (an older version's) counts until the password
    is changed after it began."""
    cut = owner_signed_out_at()
    if cut and began < cut:
        return False
    kept = session.get("pw")
    if kept is not None:
        return same_text(str(kept), owner_stamp())
    changed_at = core.settings().get("owner_password_at")
    return not changed_at or began >= changed_at


def signed_in():
    """True while this browser's sign-in counts (signed_in_now), worked out once a request: every page asks it several
    times, and each look reads the database."""
    key = tuple(session.get(name) for name in ("ok", "sid", "stamp", "who", "pw", "by"))
    known = g.get("signed_in_seen")
    if known is not None and known[0] == key:
        return known[1]
    answer = signed_in_now()
    g.signed_in_seen = (key, answer)
    return answer


def signed_in_now():
    """Whether this browser's sign-in counts: made here, not ended nor run out, and its account still the same."""
    until = session_until(session.get("sid")) if session.get("ok") else None
    if until is None:
        return False
    began = _session_began(until)
    # The owner's account lives in .env and lasts as long as the session made with its password as it is now (a new
    # one, on the Server page, ends the others). Any other admin's ends with their account, their admin rights or
    # their password, at the next page they open.
    if session.get("stamp") == "owner":
        return _owner_session_current(began)
    row = account_find(session.get("who", ""))
    if not (row and admin_by_way(row, session.get("by", "")) and not row["off"] and same_text(account_stamp(row["pass"]), session.get("stamp", ""))):
        return False
    # The account's Sign out everywhere else on the site's MY PAGE ends its sign-ins to these pages made before it too.
    cut = row["signed_out_at"] if "signed_out_at" in row.keys() else None
    return not (cut and began < cut)


def _account_ended():
    """The session itself is still good, but the account it is for is not (disabled, deleted, a new password, a restore;
    for the owner, a new password on the Server page)."""
    until = session_until(session.get("sid")) if session.get("ok") else None
    return bool(until is not None and (session.get("stamp") != "owner" or not _owner_session_current(_session_began(until))))


# The throttle's door in SignInTry: the admin pages' sign-in (the API's refused tokens count there too, api.py).
DOOR = "admin"


def _prune(now):
    for ip in list(_failures):
        _failures[ip] = [t for t in _failures[ip] if now - t < WINDOW]
        if not _failures[ip]:
            del _failures[ip]
    _all_failures[:] = [t for t in _all_failures if now - t < WINDOW]


def throttled(ip):
    """True when this address, or everyone together, failed too often recently. The overall limit
    only counts for visits through the game server, the server PC's own among them: on this
    service's own port (Kubernetes' port-forward) the owner is not locked out by guesses from the
    internet. No header a visit brings exempts it. Counted in the server's database (SignInTry), so that every replica
    counts the same tries; while it cannot be asked, by this process's own count, as before 0.12.0."""
    now = time.time()
    through_server = request.remote_addr in server_addresses()
    try:
        with db() as con:
            here, everyone = shared.tries(con, DOOR, ip, WINDOW), shared.tries(con, DOOR, None, WINDOW)
    except DB_ERRORS:
        with _failures_lock:
            _prune(now)
            here, everyone = len(_failures.get(ip, [])), len(_all_failures)
    return here >= PER_IP or (through_server and everyone >= OVERALL)


def note_failure(ip):
    """A refused sign-in from ip, for the throttle: in the database (SignInTry), else in this process's memory."""
    try:
        with db() as con:
            shared.note_try(con, DOOR, ip, window=WINDOW)
        return
    except DB_ERRORS:
        pass
    with _failures_lock:
        _failures.setdefault(ip, []).append(time.time())
        _all_failures.append(time.time())


@app.before_request
def guard():
    """Sign-in required everywhere but the sign-in page; CSRF token on every POST."""
    # The API has no sign-in, no session and no forms: a token on every request, which api.py checks (its own
    # before_request, after this one). No session cookie is read or made for it.
    if core.is_api(request.path):
        return None
    # The sign-ins through a service (sso.py) are from before anyone is signed in, from players too, and each brings its own
    # proof: a state of this browser's alone, a key that works once, the site's signature. Nothing of a session is read there.
    if request.path.startswith(core.SSO + "/"):
        return None
    # The old address leads to the new one before anything else (old_address()): a redirect, nothing read or shown.
    # The setup's one-time key (it signs in by itself) and its look at which process answers during a restart, too.
    # What runs this service asks its health, readiness and figures with no sign-in (probes.py; the figures have their
    # own rule of who may read them).
    if request.endpoint in ("login", "static", "public_css", "public_font", "public_favicon", "public_hls", "set_lang", "old_address",
                            "setup_start", "setup_ping", "admin_health", "admin_ready", "admin_metrics"):
        return None
    if not signed_in():
        # A page's own look in the background (the status page's tiles, the log as it follows): a plain refusal. A message
        # queued for it would be used up there, and the owner would come to the sign-in with no word why.
        if request.headers.get("X-Requested-With") == "fetch":
            return ("", 401)
        # A sign-in that ended: its account changed (disabled, deleted, a new password, a restore), the service restarted or
        # someone signed out in another tab, or a form came without one (then what it sent did not count). The page says
        # which, and what it had to say before stays (a restore that worked says so).
        if session.get("ok") or request.method != "GET":
            why = "login.account_changed" if _account_ended() else ("login.expired" if request.method == "GET" else "login.expired_post")
            kept = session.get("_flashes", [])
            session.clear()
            if kept:
                session["_flashes"] = kept
            flash(t(why), "bad")
        # After signing in again, a form's sender goes back to its page, not to the form's address. A page keeps its query.
        return redirect(url_for("login", next=request.full_path.rstrip("?") if request.method == "GET" else core.form_page()))
    if request.method == "POST":
        sent = request.form.get("csrf") or request.headers.get("X-CSRF", "")
        # A backup's upload the backups disk could not hold while its form was read (core.AdminRequest): said in words.
        # Nothing was taken, so nothing needs the form's token.
        if request.upload_failed is not None:
            flash(t("bak.upload_failed", detail=core.why(request.upload_failed)), "bad")
            return redirect(core.form_page())
        if not same_text(sent, session.get("csrf", "")):
            # A page left open across signing out and in again: it reloads with a valid form.
            flash(t("err.stale_form"), "bad")
            return redirect(core.form_page())
    return None


def account_hash(password, salt=None):
    """A password as the accounts table keeps it: pbkdf2_sha256$<rounds>$<salt, hex>$<hash, hex>."""
    salt = secrets.token_bytes(16) if salt is None else salt
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ACCOUNT_ROUNDS)
    return f"pbkdf2_sha256${ACCOUNT_ROUNDS}${salt.hex()}${digest.hex()}"


def account_pass_ok(stored, password):
    """Whether password is the one stored, as account_hash wrote it (with the rounds it was written with)."""
    parts = (stored or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[1].isdigit() or not 1000 <= int(parts[1]) <= 5000000:
        return False
    try:
        salt = bytes.fromhex(parts[2])
    except ValueError:
        return False
    # A password typed with the Korean keyboard on is a wrong password, not a crash.
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), salt, int(parts[1]))
    return hmac.compare_digest(digest.hex(), parts[3])

# What an ID that is not there is checked against: as slow as one that is, so that the time taken does not tell which
# IDs there are.
_NOBODY = account_hash(secrets.token_urlsafe(12))


def account_password():
    """A password for a new account, or a new one for an account: ten of ACCOUNT_LETTERS, about 50 bits."""
    return "".join(secrets.choice(ACCOUNT_LETTERS) for _ in range(10))


def account_stamp(stored):
    """What a session keeps of an account's password so that a new password ends it: not the hash itself, which the
    browser could read out of its cookie."""
    return hashlib.sha256(stored.encode("utf-8")).hexdigest()[:20]


# An account's admin rights as they are at the moment given as its parameter, which every page and token goes by: those that a
# sign-in service's rules gave end a while after the person's last sign-in through it (admin_until), as whoever is switched off
# there never comes back to be told so.
ADMIN_NOW = "CASE WHEN admin = 1 AND (admin_until IS NULL OR admin_until > ?) THEN 1 ELSE 0 END AS admin"


def account_find(name):
    """An account by its ID, whatever the letter case, as a row; None when there is none or no database to ask."""
    if not ACCOUNT_NAME.fullmatch(name or ""):
        return None
    try:
        with db() as con:
            # Its columns named (a network database's own row number is no part of an account).
            return con.execute("SELECT name, pass, note, " + ADMIN_NOW + ", created_at, signed_in_at, off, guid, signed_out_at, admin_until, admin_by "
                               "FROM SiteUser WHERE name = ?", (int(time.time()), name)).fetchone()
    except DB_ERRORS:
        return None


def admin_by_way(row, by):
    """Whether an account's admin rights count for whoever came in by a way: by "" for its own password, else the id of the
    sign-in service. Rights that a service's rules gave are its person's, and count for a sign-in through it alone: someone else
    may have the account's password, or sign in to it through another service."""
    return bool(row["admin"]) and (row["admin_until"] is None or row["admin_by"] == by)


def game_players(con):
    """Every player of the game (not the server's own check account), by name, for linking an account to one:
    [(guid, name)]. Two with one name are told apart by their number, as on the Plays tab."""
    rows = con.execute(f"SELECT guid, nickname FROM ({core.PLAYER_ROWS}) AS p", (core.CHECK_UDID,)).fetchall()
    named = sorted(((r["guid"], (r["nickname"] or "").strip() or tp("player.fallback", id=r["guid"])) for r in rows), key=lambda p: (p[1].lower(), p[0]))
    names = [name for _, name in named]
    return [(guid, f"{name} ({guid})" if names.count(name) > 1 else name) for guid, name in named]


def player_choice(value, players):
    """The player a form's choice names: None for none, the guid of one of players, or False for anything else."""
    if value in ("", None):
        return None
    if str(value).isdigit() and int(value) in {guid for guid, _ in players}:
        return int(value)
    return False


def new_account(name, password, note="", admin_rights=False, guid=None):
    """Makes an account for the owner's people, as account_create() does, after a look whether its ID can be one. Raises
    Refused: id_taken, in its own words where it is somebody's of a directory."""
    if not same_text(name.lower(), core.ADMIN_USER.lower()) and account_find(name) is None and id_known(name):
        raise Refused(409, "id_taken", t("acc.known", name=name))
    if not account_create(name, password, note, admin_rights, guid):
        raise Refused(409, "id_taken", t("acc.taken", name=name))


def account_create(name, password, note="", admin_rights=False, guid=None):
    """Makes an account, linked to the game player guid when given; False when its ID is taken (by an account, or by
    the owner's)."""
    if name.lower() == core.ADMIN_USER.lower():
        return False
    try:
        with db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, guid) VALUES (?, ?, ?, ?, ?, ?)",
                        (name, account_hash(password), note, 1 if admin_rights else 0, int(time.time()), guid))
        return True
    except core.DbError as e:
        # The ID taken (its key, whatever its letter case): no account made. Anything else is the database's own trouble.
        if e.kind == "constraint":
            return False
        raise


def id_known(name):
    """Whether a directory in use knows an ID, which no account has yet, as somebody's: the account they get at their first
    sign-in has it. One that does not answer in time knows nobody."""
    try:
        with db() as con:
            return handoff.known_elsewhere(con, name, "", core.ADMIN_USER)
    except DB_ERRORS:
        return False


def accounts_count():
    """How many accounts there are, and how many of them can sign in to the site; (None, None) when the database cannot
    say."""
    try:
        with db() as con:
            # The accounts that are on counted by a CASE: PostgreSQL sums no comparison, and SQLite's count is the same.
            return tuple(con.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN off = 0 THEN 1 ELSE 0 END), 0) FROM SiteUser")
                         .fetchone())
    except DB_ERRORS:
        return None, None


def admin_check(name, password):
    """Who an ID and a password sign in as on these pages: (ID, stamp) for the owner (.env) or for an account with admin
    rights that is on. For the right password of any other account False, or where a sign-in service gave it its rights the
    service's id: they count for a sign-in through it (admin_by_way). None for a wrong one. Every way through does the same slow
    work, so that the time tells nothing."""
    if same_text(name.lower(), core.ADMIN_USER.lower()):
        account_pass_ok(_NOBODY, password)
        return (core.ADMIN_USER, "owner") if core.PASSWORD and same_text(password, core.PASSWORD) else None
    row = account_find(name)
    ok = account_pass_ok(row["pass"] if row else _NOBODY, password)
    if row and ok and admin_by_way(row, "") and not row["off"]:
        return row["name"], account_stamp(row["pass"])
    # The right password of a site account without admin rights (or one turned off): told so, not called wrong.
    if row and ok:
        return row["admin_by"] if row["admin"] and not row["off"] else False
    return None


def admin_account(name, by=""):
    """(ID, stamp) of an account with admin rights that is on, as admin_check() gives it once its password was right; None for
    any other. by: the sign-in service its person came through. Never the owner's: that one has no row."""
    row = account_find(name)
    return (row["name"], account_stamp(row["pass"])) if row and admin_by_way(row, by) and not row["off"] else None


def service_told(token):
    """What a sign-in through a service that did not go through says on this page, and the service's name where another account
    there may do ("" where not); ("", "") for a token that is none or was read."""
    from . import signin_page
    try:
        with db() as con:
            came = handoff.told(con, token)
    except DB_ERRORS:
        came = None
    return (signin_page.said(*came), came[2] if came[1] in signin_page.ANOTHER else "") if came else ("", "")


def sign_in_as(account, stamp, by=""):
    """This browser signed in to these pages as account (stamp: what admin_check() or admin_account() gave with it; by: the
    sign-in service it came through): a new session in place of whatever it had."""
    session.clear()
    session.permanent = True
    sid = session_begin(account)
    session.update(ok=True, sid=sid, csrf=secrets.token_urlsafe(24), who=account, stamp=stamp, by=by)
    if stamp == "owner":
        # The owner's: what of the owner's password it was made with, which a new one ends (owner_stamp()).
        session["pw"] = owner_stamp()
        return
    # When an account last came in, for the list of accounts (the owner's is not in it).
    try:
        with db() as con:
            con.execute("UPDATE SiteUser SET signed_in_at = ? WHERE name = ?", (int(time.time()), account))
    except DB_ERRORS:
        pass


# The owner's account for the players' site too: the site signs people in with the accounts' table, which has no row
# for the owner (that account lives in .env, here). The server's database gives the site the owner's ID and password as
# the table would keep them (ServerKey owner, owner.py), so the ID and password the console and .env name open both doors;
# rewritten when the password in .env changed, kept otherwise (its salt with it, so a sign-in on the site outlives a
# restart).
def owner_file_write():
    """The owner's account for the site made right for the owner's account as it is in .env now (gone when no password is
    set). Quietly does nothing when the database cannot take it: the admin pages still work, and the site keeps its own
    accounts. Returns what it did ("kept", "written", "removed", "failed"), which the repair and the Server page report.
    A process that was not given the password at all (a worker of its own beside a database server) knows nothing of the
    owner's account: the row stays as the admin pages wrote it."""
    if not core.PASSWORD and not core.PASSWORD_GIVEN:
        return "kept"
    try:
        with db() as con:
            # The account's own rules (owner.py, which the repair uses too), with these pages' own way of keeping a
            # password.
            return owner.write_key(con, core.ADMIN_USER, core.PASSWORD, account_hash, account_pass_ok)
    except DB_ERRORS:
        return "failed"


def owner_file_at_start():
    """owner_file_write() as this service starts. Written over one that was there: the owner's password changed in .env
    since the last start (the command line's password, or .env edited by hand), and the owner's sign-ins to these pages
    from before the change end with it, as the Server page's change ends them: those without the password's stamp too (the
    moment of the change, owner_password_at). Returns what owner_file_write() did; "failed" while the database cannot
    take it, and the start's work tries again (core.at_start)."""
    try:
        with db() as con:
            existed = owner.read_key(con) is not None
    except DB_ERRORS:
        return "failed"
    done = owner_file_write()
    if done == "written" and existed:
        try:
            core.save_settings(owner_password_at=int(time.time()))
        except OSError:
            # The stamped sign-ins end anyway (their stamp is of the old password).
            pass
    return done


# At start, once the database is there: the owner signs in to the site with what .env says from the first page on.
core.at_start(lambda: owner_file_at_start() != "failed")
# An owner's ID the site does not take: said in the log at the start, as the Status page says it (status.attention).
if not owner.OWNER_ID.fullmatch(core.ADMIN_USER):
    app.logger.warning("the owner's ID %r cannot sign in to the players' site: an ID there is 1 to 40 letters (A-Z, a-z), "
                       "digits, '.', '_' or '-'; change ADMIN_USER and start the server again", core.ADMIN_USER)


@app.route(BASE + "/login", methods=["GET", "POST"])
def login():
    if not core.PASSWORD:
        return render_template("login.html", disabled=True)
    # A service whose button stands right by the page's words: the one they send to, or the one another account is asked for at.
    now = other = ""
    if request.method == "GET" and request.args.get("sso"):
        # Back from a sign-in service that let nobody in (sso.py): what came of it, said once.
        came, other = service_told(request.args["sso"])
        if came:
            flash(came, "bad")
    # Already signed in: nothing to do here.
    if request.method == "GET" and signed_in():
        return redirect(core.page_of(request.args.get("next")))
    name = ""
    if request.method == "POST":
        # A sign-in form is a few hundred bytes; refuse anything bigger before reading it.
        if (request.content_length or 0) > 4096:
            abort(413)
        ip = client_ip()
        # The ID as typed, for the form again after a wrong password, and for the log of changes: as long as an ID of a
        # directory can be, an address among them (a longer one is nobody's).
        name = request.form.get("name", "").strip()[:handoff.LOGIN_MOST + 1]
        who = None if throttled(ip) else admin_check(name, request.form.get("password", ""))
        if throttled(ip):
            # Noted too: a sign-in that is refused for this reason must show in the log of changes.
            changed("login:throttled", noted(name, ip))
            metrics.signin("admin", "throttled")
            flash(t("login.throttled"), "bad")
        elif who is False:
            # The site's account, right password, but not one of these pages' accounts.
            metrics.signin("admin", "not_allowed")
            note_failure(ip)
            changed("login:no_rights", noted(name, ip))
            flash(t("login.no_rights"), "bad")
        else:
            # Neither the owner nor an account here with that password: a directory's person, where one serves these pages. Who has
            # admin rights by a sign-in service alone is one too, as their password may be the same there.
            came, service = None if isinstance(who, tuple) else directory_check(name, request.form.get("password", ""), ip), ""
            if came is not None and came.ok:
                who, service = admin_account(came.account, came.provider), came.provider
            if isinstance(who, str):
                now, who = by_service(name, ip, who), None
            elif not who:
                refused(name, ip, came)
            if who:
                sign_in_as(*who, by=service)
                changed("login:ok", noted(who[0], ip, came.name if came else ""))
                metrics.signin("admin", "ok")
                return redirect(core.page_of(request.args.get("next")))
    # The sign-in services that serve these pages, under the form.
    from . import signin_page
    return render_template("login.html", disabled=False, name=name, ways=signin_page.ways("admin", now=now, other=other))


def noted(name, *rest):
    """A sign-in as the record of changes has it: the ID, the address it came from, the service. A long ID is cut where all of
    them do not fit, never the address after it."""
    rest = ", ".join(x for x in rest if x)
    most = max(20, core.TARGET_MOST - len(rest) - 2)
    return ", ".join(x for x in (name if len(name) <= most else name[:most - 1] + "…", rest) if x)


def directory_check(name, password, ip):
    """What the directories that serve these pages say of an ID and a password the accounts here did not sign in
    (signin/handoff.py's Arrived), or None where none is asked: the owner's ID, an account with a password of its own and no
    link to one, a server without one."""
    if same_text(name.lower(), core.ADMIN_USER.lower()):
        return None
    try:
        with db() as con:
            if not handoff.asks_directories(con, name, con.row("SELECT name, pass FROM SiteUser WHERE name = ?", (name,))):
                return None
            return handoff.check_password(con, name, password, "admin", core.ADMIN_USER, ip)
    except DB_ERRORS:
        # As a wrong one: the accounts cannot be read either.
        return None


def by_service(name, ip, service):
    """The right password of an account whose admin rights a sign-in service gave, said: they count for a sign-in through it. The
    service's name, whose button the page has right there; "" for one that was removed."""
    try:
        with db() as con:
            provider = providers.one(con, service)
    except DB_ERRORS:
        provider = None
    metrics.signin("admin", "not_allowed")
    note_failure(ip)
    changed("login:no_rights", noted(name, ip))
    # (A service that was removed gives nobody a way in.)
    flash(t("sso.person_rights_by_service", who=name, name=provider.name) if provider is not None else t("login.no_rights"), "bad")
    return provider.name if provider is not None else ""


def refused(name, ip, came):
    """A sign-in that nobody took, said and noted. came: what a directory said of it, None where none was asked."""
    from . import signin_page
    outcome, why = (came.outcome, came.why) if came is not None else ("wrong", "")
    if outcome == "ok":
        # Its account was switched off, or lost its admin rights, in this moment.
        outcome, why = "not_allowed", "not_admin"
    metrics.signin("admin", outcome)
    changed("login:failed", noted(name, ip, came.name if came else ""))
    # One that a directory takes back (a person of its own while it is away, a right password that may not sign in) is no guess.
    if came is None or came.counts:
        note_failure(ip)
    # (A person whose password was typed wrong too often is told until when their directory is not asked.)
    flash(t("login.wrong") if outcome == "wrong" and why not in ("person_tries", "person_stopped")
          else signin_page.said(outcome, why, came.name, came.who or name, minutes=came.values.get("minutes", "")), "bad")


@app.route(BASE + "/logout", methods=["POST"])
def logout():
    # The cookie may have been copied: this sign-in no longer counts anywhere.
    session_end(session.get("sid"))
    session.clear()
    changed("logout:", client_ip())
    flash(t("login.signed_out"), "ok")
    # By the service this browser signed in with, where that is to be signed out of too (sso.py); else straight on.
    return redirect(core.SSO + "/out?door=admin")
