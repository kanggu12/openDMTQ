"""What every admin page shares: the settings, the Flask application, the languages, the database handle, the game
server's health, the words for errors and the note of what changed.

Run: gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 opendmtq_tools.admin:app
(the sign-ins, the throttle, the jobs and the values shown once live in the database, so that with a network database
several of these processes, or replicas, answer alike)
"""

import contextlib
import datetime
import errno
import functools
import hmac
import html
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from flask import Flask, Request, abort, flash, g, has_request_context, jsonify, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from markupsafe import Markup

from .. import shared, songs, strings
from ..data import db as dbm
from ..data import schema as db_schema
from ..data import settings as db_settings
from ..data.db import DbError
from . import insights

# Container paths, mounted by compose (or the Kubernetes sidecar).
DB = os.environ.get("OPENDMTQ_DB", "/data/dmtq.db3")
LOGS = os.environ.get("OPENDMTQ_LOGS", "/data/logs")
APK = os.environ.get("OPENDMTQ_APK", "/apk")

# Python for the tools these pages run: this service's own (python3 in the image, the install's own on a host install),
# isolated from the user's environment (-I), and writing UTF-8 whatever the system's code page (-X utf8): on Windows a
# folder name the code page lacks would stop the import otherwise.
PYTHON = [sys.executable, "-I", "-X", "utf8"]
BACKUPS = os.environ.get("OPENDMTQ_BACKUPS", "/backups")
SERVER_URL = os.environ.get("SERVER_URL", "http://server:8080")
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "")


def env_file_value(name):
    """A setting as the server PC's own install keeps it in .env (OPENDMTQ_ENV_FILE, on a host install and the Windows
    bundle), read as Docker Compose and the command line read the file: the last line that sets it, quotes and an inline
    comment taken off. None without such a file, or without the setting in it."""
    path = os.environ.get("OPENDMTQ_ENV_FILE", "")
    if os.environ.get("OPENDMTQ_HOST_INSTALL") != "yes" or not path:
        return None
    try:
        # Notepad's byte order mark in front is no part of the first key.
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    found = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # export KEY=value is the same setting.
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep or key.strip() != name:
            continue
        value = value.strip()
        # Matching outer quotes are no part of the value; an unquoted one ends at " #".
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        found = value
    return found


def configured_password():
    """The owner's password at this service's start. On the server PC's own install, .env's as it is now: the host program
    hands this service the settings it read at its own start, and one it starts again after a crash would bring back a
    password changed since on the Server page (the owner's sign-in for the site with it). Elsewhere, what the service was
    started with (Docker Compose and Kubernetes start it anew with .env's or the Secret's)."""
    kept = env_file_value("ADMIN_PASSWORD")
    return kept if kept is not None else os.environ.get("ADMIN_PASSWORD", "")


PASSWORD = configured_password()
# Whether this process was given a password at all, an empty one too (none is set: these pages are off). The worker's pod is
# given none, as it signs nobody in: what its modules' start would do with the owner's sign-in is not its to do.
PASSWORD_GIVEN = env_file_value("ADMIN_PASSWORD") is not None or "ADMIN_PASSWORD" in os.environ
CHECK_UDID = "opendmtq-check"

# One row per player: scores are saved under the guid, and a transfer code gives a second phone's
# Member row the same guid. The same pick as the public site (portal/ranking_lib.php PLAYER_ROWS); the
# check account is left out.
# The subquery has a name of its own (AS picked, as the site's): MySQL, MariaDB and PostgreSQL refuse one without, and
# SQLite takes it alike. Whoever reads from it names it too (FROM ({PLAYER_ROWS}) AS p).
PLAYER_ROWS = """SELECT guid, nickname FROM (
        SELECT CAST(guid AS INTEGER) AS guid, nickname,
               ROW_NUMBER() OVER (PARTITION BY CAST(guid AS INTEGER)
                                  ORDER BY (id = CAST(guid AS INTEGER)) DESC, id ASC) AS pick
          FROM Member WHERE udid IS NOT ? AND guid IS NOT NULL) AS picked
     WHERE pick = 1"""

# The owner's own admin account, from .env. It signs in without the database, so that these pages can still restore
# one that is damaged.
ADMIN_USER = os.environ.get("ADMIN_USER", "") or "admin"

# The settings of these pages themselves, one ServerState row each (they were admin-settings.json beside the database until
# 0.12.0, which the migrations copied in): the daily backup's switch, when the owner's password last changed, the in-game
# maintenance notice's last words. What each is when nothing was ever set.
SETTING_DEFAULTS = {"auto_backup": True}
SETTING_NAMES = ("auto_backup", "owner_password_at", "maintenance_message")

# A backup carries the added songs, so it may be much bigger than one song package.
MAX_BACKUP = 1024 * 1024 * 1024

# What a visitor who has not signed in may send: the sign-in form is a few hundred bytes.
MAX_SIGNED_OUT = 16 * 1024

# The most of a refused upload read and thrown away so that its answer arrives (too_large()). Past this
# the connection simply closes.
MAX_DISCARD = 8 * 1024 * 1024 * 1024

# The API (api.py): its address, beside these pages' own, and the version in it. A later version that changes what a route
# answers would come in beside this one.
API = "/opendmtq/api"
API_V1 = API + "/v1"

# What one request to the API may send: a JSON body is a few hundred bytes. The routes that take a file have their own
# limit, the page's for the same file: api.py names them here (endpoint: bytes), with the ones whose file waits on the
# backups disk.
API_MAX_JSON = 1024 * 1024
API_LIMITS = {}
API_TO_BACKUPS = set()


def is_api(path):
    """True for an address of the API: the pages' rules (sign-in, form tokens, the page's language) are not its rules."""
    return path == API or path.startswith(API + "/")


def in_api():
    """True while a request to the API is answered."""
    return has_request_context() and is_api(request.path)


class AdminRequest(Request):
    """Upload limits per page: the backup upload takes more than a song package, and nothing big
    is read for a visitor without the password (this limit also stops a chunked body, which has no
    length to check first)."""

    @property
    def max_content_length(self):
        # The API: a caller whose token has not passed sends nothing big either; past it, each route's own limit. The command line on
        # the server PC has no token (admin/command.py).
        if is_api(self.path):
            return API_LIMITS.get(self.endpoint, API_MAX_JSON) if g.get("api_token") or g.get("api_here") else MAX_SIGNED_OUT
        if not auth.signed_in():
            return MAX_SIGNED_OUT
        return MAX_BACKUP if self.endpoint == "backups_page" else songs.MAX_PACKAGE

    def spools_to_backups(self):
        """True for the requests whose upload waits on the backups disk while the form is read (_get_file_stream)."""
        return self.endpoint == "backups_page" or self.endpoint in API_TO_BACKUPS

    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        # A backup waits on the backups disk, not in this container's /tmp (memory, shared with builds). The API's upload
        # of one too.
        if self.spools_to_backups():
            os.makedirs(BACKUPS, exist_ok=True)
            return tempfile.TemporaryFile(dir=BACKUPS)
        return super()._get_file_stream(total_content_length, content_type, filename, content_length)

    # Why a backup's upload could not be written where it waits while the form was read (a full backups disk), for what
    # the page and the API say of it (auth.guard, api.the_file); None while nothing went wrong.
    upload_failed = None

    def _load_form_data(self):
        try:
            super()._load_form_data()
        except OSError as e:
            # Only an upload that waits on the backups disk: any other failure is what it is.
            if not self.spools_to_backups():
                raise
            self.upload_failed = e
            # What is left of the body, read and let go: a browser still sending it takes an answer that comes before
            # it is all read for a broken connection, and shows nothing of it.
            rest = self._get_stream_for_parsing()
            try:
                while rest.read(1024 * 1024):
                    pass
            except Exception:  # noqa: BLE001 - a sender that went away: nothing more to read
                pass
            # Nothing of the form, as with an empty one: the request goes on to say why (the stream read to its end).
            d = self.__dict__
            d["stream"], d["form"], d["files"] = io.BytesIO(), self.parameter_storage_class(), self.parameter_storage_class()

    @functools.cached_property
    def page_lang(self):
        """This request's page language (lang()), worked out once: a page asks for it for every word it shows, some twenty
        thousand times on the Players page of a thousand players, and a missing cookie costs an exception each time. The
        API speaks English to every caller."""
        if is_api(self.path):
            return "en"
        return "ko" if self.cookies.get(LANG_COOKIE) == "ko" else "en"


class Refused(Exception):
    """An action that did not happen, and why, for a page and the API alike (each action is one function both call).
    words: what the page says, made in the page's language (English on the API), or None where the page says nothing
    (it was so already). status and code: what the API answers. message: the API's own sentence where the page has no
    words. tone: the page's colour for the words ("bad", or "ok" where nothing went wrong). extra: what a page needs to
    answer it (the address typed, limits waiting for a yes)."""

    def __init__(self, status, code, words=None, message=None, tone="bad", **extra):
        super().__init__(code)
        self.status, self.code, self.words, self.message, self.tone, self.extra = status, code, words, message, tone, extra

    def sentence(self):
        """The API's message: its own sentence, else the page's words as plain text."""
        return self.message or plain(self.words)


def plain(words):
    """Words made for a page as plain text: their markup out, what it escaped back (a name with a < in it stays one)."""
    return html.unescape(re.sub(r"<[^>]+>", "", str(words or "")))


def json_error(status, code, message, headers=None, extra=None):
    """The API's answer to what it cannot do: {"error": {"code", "message"}} with its status, and extra's fields beside
    them where an error has more to say (the folder the setup's picker opens instead, say)."""
    response = jsonify(error={"code": code, "message": message, **(extra or {})})
    response.status_code = status
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response

# Where these pages live: under the players' site's own address, so that the server has one tree (/opendmtq for the
# players, /opendmtq/admin for the owner). Until 2026-11 they were at /admin, which now leads here (old_address()).
BASE = "/opendmtq/admin"

# The addresses of the sign-ins through a service (sso.py), beside them: they work from anywhere the players' site does.
SSO = "/opendmtq/sso"

app = Flask(__name__, static_url_path=BASE + "/static")

app.request_class = AdminRequest


class AdminResponse(app.response_class):
    """An answer of the admin service."""

    # A page sent on to keeps the address the browser is at. (Ubuntu 22.04's Werkzeug wrote the address this service was asked
    # by before it, which behind an owner's own HTTPS proxy is another than the browser's.)
    autocorrect_location_header = False


app.response_class = AdminResponse


@app.before_request
def request_started():
    """When this request began, for its time in the figures (probes.request_counted): the first of every before_request,
    so that a request the sign-in gate answers counts its time too."""
    g.metrics_started = time.perf_counter()


def session_key():
    """The key that signs the session cookie: ServerKey admin_cookie in the server's database (admin-session.key beside
    it until 0.12.0, which the migrations copied in; else made with the database by them), where a database lacks it made
    once by whichever process or replica asks first, and read back by every other, so that a restart, or a request another
    replica answers, signs nobody out. None while the database cannot be asked, or holds no key of 64 hexadecimal
    digits."""
    try:
        with db() as con:
            # Where none is kept yet, the key this run signs with already (as random as a new one): the sign-ins made
            # while the database could not be read (a damaged one the owner then restored) stay signed.
            kept = shared.secret(con, "admin_cookie", lambda: this_runs_key().hex())
    except DB_ERRORS:
        return None
    try:
        key = bytes.fromhex(str(kept).strip())
    except ValueError:
        return None
    return key if len(key) == 32 else None


def this_runs_key():
    """The key this run signs the session cookie with now: the database's, or the one made for this run alone."""
    key = app.secret_key
    return key if isinstance(key, bytes) and len(key) == 32 else secrets.token_bytes(32)


# Whether app.secret_key is the database's key yet: until then a key for this run alone, which the next look replaces
# (sign-ins made meanwhile end with it, as they did before 0.12.0 where the folder could not be written).
_kept_key = False


def ensure_session_key():
    """app.secret_key made the database's key (session_key()) once it can be read: at this service's start, else at the
    first request after the database answers. Costs nothing once done."""
    global _kept_key
    if _kept_key:
        return
    key = session_key()
    if key is not None:
        app.secret_key = key
        _kept_key = True


class KeptKeySessions(SecureCookieSessionInterface):
    """Flask's signed cookie, its key taken from the database before any cookie is read or written (the session is opened
    before any before_request runs): a cookie signed by another replica, or before a restart, reads as signed."""

    def get_signing_serializer(self, flask_app):
        ensure_session_key()
        return super().get_signing_serializer(flask_app)


# For this run alone until the database's key is read (ensure_session_key): never a fixed one.
app.secret_key = secrets.token_bytes(32)
app.session_interface = KeptKeySessions()

# Lax, not Strict: a link from the public site (plain HTTP, to these pages over HTTPS, which browsers
# count as another site) must arrive signed in. Every POST carries the CSRF token all the same.
# (Upload limits come from AdminRequest, not MAX_CONTENT_LENGTH.)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_PATH=BASE, PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12))


def form_page():
    """The admin page a form was sent from (many forms post to an address with no page of its
    own), or the dashboard."""
    path = urllib.parse.urlsplit(request.referrer or "").path
    return path if path.startswith(BASE + "/") and path != BASE + "/login" else url_for("dashboard")


def same_text(a, b):
    """Constant-time comparison of two texts. compare_digest refuses a str with anything but ASCII in it: a
    password typed with the Korean keyboard on must be a wrong password, not a crash."""
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))

# The chosen language, shared with the portal: the same cookie name and path as LANG_COOKIE in
# server/portal/lib.php, and cookies do not care about ports.
LANG_COOKIE = "opendmtq_lang"
LANG_DAYS = 365


# Who acts, and in which language, in the work of a form that runs as a job (jobs.start_page_task): it runs in a thread of
# its own, after the request that started it has ended.
_acting = threading.local()


@contextlib.contextmanager
def acting_as(language, who):
    """Inside, in this thread: lang() is language and changed() notes the change by who, as in the request that started
    the job."""
    _acting.lang, _acting.who = language, who
    try:
        yield
    finally:
        _acting.lang = _acting.who = None


def lang():
    """The page language: what the visitor chose in the switch, else English. The browser's language does not decide:
    the switch is on every page. A job of a form speaks the language of the request that started it (acting_as). Outside
    a request otherwise (a test, a command's job), English. The API speaks English to every caller."""
    if getattr(_acting, "lang", None):
        return _acting.lang
    if not has_request_context():
        return "en"
    # The request's own, read once (AdminRequest.page_lang); a request of another kind (none here) as it says.
    known = getattr(request, "page_lang", None)
    if known is not None:
        return known
    return "en" if in_api() else "ko" if request.cookies.get(LANG_COOKIE) == "ko" else "en"


# The words that say where an error's details are: Docker's command (./opendmtq logs admin) in a container; on a host
# install and the Windows zip, which have no logs command, the file these pages' own output goes to (the host program's
# programs.log, data/state/logs), by its path: the second words of each.
LOG_WORDS = {"err.see_log": "err.see_log_file", "err.text": "err.text_file", "job.failed": "job.failed_file"}


def log_words(key, values):
    """The key for these words on this install (LOG_WORDS: the log file's words on a host install and the Windows zip,
    its path among the values), else the key as it is."""
    if key in LOG_WORDS and os.environ.get("OPENDMTQ_HOST_INSTALL") == "yes":
        values.setdefault("log", os.path.join(LOGS, "programs.log"))
        return LOG_WORDS[key]
    return key


def t(key, **values):
    """The text for key in the page language, as HTML: the table's own markup stays and every value is
    escaped. Fit for flash() and {{ }} in the pages. A count of one takes the words for one (strings.raw_text)."""
    key = log_words(key, values)
    raw = strings.raw_text(lang(), key, values)
    return key if raw is None else Markup(raw).format(**values)


def tp(key, **values):
    """The same as plain text, unescaped, for what is not HTML: confirm() dialogs and scripts, through
    |tojson. Only for those: escaping happens nowhere else on this path."""
    key = log_words(key, values)
    return strings.text(lang(), key, **values)


def said(e):
    """What an exception says in the page language: song errors have words of ours, others their own."""
    return t(e.key, **e.values) if isinstance(e, songs.SongError) else str(e)


# A release's file the tools refused for its signature, by the English sentence signing.py and runtime.py word it with
# (the tools note it so, for the log and the command line): the key of the same in the pages' words, and its values.
REFUSALS = (
    (re.compile(r"^(?P<file>\S+) is not the file the release signed$"), "release.unsigned_file"),
    (re.compile(r"^(?P<file>\S+) is not signed by the OpenDMTQ project$"), "release.unsigned_sums"),
    (re.compile(r"^the release (?P<v>\S+) has no signed checksums$"), "release.no_sums"),
)


# What the tools note when a release's file could not be had at all (no way to the release's site, or an answer that was
# no file): no refusal of the file. What the site handed out stays, and the App page's own lines say what it hands out.
NOT_REACHED = re.compile(r"^could not (ask|fetch) ")


def refusal(sentence, general=None):
    """A release's file the tools refused for its signature, by the English sentence they noted (REFUSALS), in the page
    language as HTML; any other refusal in the words of `general` (a key of strings.py that takes {why}), with the tools'
    own sentence; None for no sentence, for a fetch that only failed (NOT_REACHED), and for another sentence without
    `general`."""
    text = (sentence or "").strip()
    # The signature's own refusals, each in words of its own.
    for pattern, key in REFUSALS:
        found = pattern.match(text)
        if found:
            return t(key, **found.groupdict())
    # Any other refusal after what it was of, in the tools' own sentence (escaped as any value is).
    if general and text and not NOT_REACHED.match(text):
        return t(general, why=text)
    return None


def server_name():
    """The server's name in the app's title, as patch_apk.server_name() decides for this address:
    SERVER_NAME, or the address exactly as set, port included (several servers can share a host)."""
    return os.environ.get("SERVER_NAME", "").strip() or PUBLIC_HOST


def lan_only(address):
    """True for a private IPv4 address: phones must share the server's network, and the site stays on plain HTTP there."""
    host = re.sub(r":\d+$", "", address)
    return bool(re.fullmatch(r"(10\.\d+|192\.168|172\.(1[6-9]|2\d|3[01])|127\.\d+)\.\d+\.\d+", host))


def site_scheme(health):
    """How visitors reach the public site by its address, as the server itself sends them there (plain_pages in
    server/entrypoint.sh): over HTTPS where it has that, except on a local network address."""
    return "https" if (health or {}).get("https") and not lan_only(PUBLIC_HOST) else "http"


def app_name():
    """The app's name on players' devices."""
    return f"TECHNIKA Q ({server_name()})"


def by_keys(row):
    """True when a row of Play (a best) or PlayLog (a play) was played with the keyboard: its keys column, which the game
    server's save keeps (server/game/src/game.php). A database the server has not brought up to date has no such column
    (the admin service can be up first after an upgrade, server/game/bin/setup-db.php adds it): every play there is one by
    touch."""
    return "keys" in row.keys() and bool(row["keys"])


def keys_mark():
    """The keyboard's mark before a score a keyboard play made, as the site draws it (lib.php keys_mark(), .keys-mark in the
    portal's style.css), its words in the page's language as its title and as its name for a screen reader."""
    words = t("mark.keys")
    # Its words beside it under a pointer, on a finger's press and on the keyboard's focus (admin.js), and its name for a
    # screen reader.
    return Markup('<span class="keys-mark" role="img" aria-label="{}" data-tip="{}" tabindex="0"></span>').format(words, words)


def app_name_html(label=None):
    """An app's name as HTML, styled as a name (.app-name in the portal's style.css): the title, then the
    server's name in pieces that stay whole, so a long address wraps after a dot or before the port and
    never at a hyphen. Without a label, this server's app."""
    label = label or app_name()
    title, _, rest = label.partition(" (")
    pieces = [p for p in re.split(r"(?<=[.\s])|(?=:\d+$)", rest.removesuffix(")")) if p]
    parts = Markup("<wbr>").join(Markup("<span>{}</span>").format(p) for p in pieces)
    if not rest:
        return Markup('<span class="app-name">{}</span>').format(label)
    return Markup('<span class="app-name">{} <span class="addr">({})</span></span>').format(title, parts)


# With or without its slash, as one rule: a second rule for "/admin" would make the router redirect between them, and the
# sign-in gate (guard()) would send that visit to the sign-in page instead.
@app.route("/admin/", defaults={"rest": ""}, methods=["GET", "HEAD", "POST"], strict_slashes=False)
@app.route("/admin/<path:rest>", methods=["GET", "HEAD", "POST"])
def old_address(rest):
    """These pages' address until 2026-11 (/admin/...): the same page at its address now (BASE), with its query. 308 keeps
    a form's POST a POST with its body, and is permanent, so a bookmark or a link learns the new address."""
    target = f"{BASE}/{rest}"
    if not target.isprintable():
        # (A line end in it is no page's, and would be refused where the new address is written.)
        target = BASE + "/"
    if request.query_string:
        target += "?" + request.query_string.decode("latin-1")
    return redirect(target, 308)


# The longest address of a page that a visitor is sent on to.
PAGE_MOST = 1000


def fits(page):
    """Whether page, as an address' next= or a sign-in kept it, can be sent to a browser at all: not endless, and without a line
    end or the like, which no address has and which is refused where the answer's address is written."""
    return len(page) <= PAGE_MOST and page.isprintable()


def page_of(target):
    """target where it is one of these pages, else the first one: a path under their address, never another site."""
    target = str(target or "")
    return target if fits(target) and target.startswith(BASE + "/") else url_for("dashboard")


@app.route(BASE + "/lang")
def set_lang():
    """The language switch: remembers the choice and goes back to the page it was pressed on."""
    response = redirect(page_of(request.args.get("next")), 303)
    return lang_kept(response, request.args["to"]) if request.args.get("to") in strings.STRINGS else response


def lang_kept(response, code):
    """response with the visitor's language from now on, on these pages and the site's."""
    response.set_cookie(LANG_COOKIE, code, max_age=LANG_DAYS * 86400, path="/", samesite="Lax", httponly=True)
    return response


@app.after_request
def vary_by_language(response):
    """The same address has two languages, so caches keep one copy of each."""
    response.vary.add("Cookie")
    # Back after signing out must not bring a signed-in page out of the browser's cache.
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"
    return response


# What every answer of these pages and their API tells the browser. No page of theirs is ever framed, by them or by the
# site: another site's frame could put an admin's clicks on buttons it hides (DENY). A file is what its type says,
# never what the browser guesses from its bytes (nosniff). A link to another address takes no address of these pages
# with it, a recording's or a player's (same-origin).
SECURITY_HEADERS = {"X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}


@app.after_request
def security_headers(response):
    """SECURITY_HEADERS on every answer, unless the answer set one of its own."""
    for name, value in SECURITY_HEADERS.items():
        # setdefault: a value an answer chose for itself stays.
        response.headers.setdefault(name, value)
    return response


# The types of the pages' own files (static/), which Flask takes from the system's list. Under nosniff a browser runs a
# script only when it is sent as one, and on Windows that list comes from the registry, where some programs make .js
# text/plain: admin.js would then never run there.
STATIC_TYPES = {".js": "text/javascript", ".css": "text/css"}


def static_types():
    """Puts STATIC_TYPES over what the system says. Called once here, before any request is answered."""
    for ending, kind in STATIC_TYPES.items():
        # add_type reads the system's list first when nothing has yet, so this comes after it and stays.
        mimetypes.add_type(kind, ending)


static_types()


def own_port():
    """The server's own port as it started with it (LISTEN_PORT, which its host program and Docker Compose give these
    pages), or None where none is given (Kubernetes, a start of an earlier version): the address's port may be a router's,
    forwarded to it."""
    own = str(os.environ.get("LISTEN_PORT") or "").strip()
    # A port as a number from 1 to 65535; anything else is no port of its own to name.
    return int(own) if own.isdigit() and 1 <= int(own) <= 65535 else None


def public_url():
    """Where links to the public site point. Through the server (it passes /opendmtq/admin on), the site is
    on the same address. On the admin's own port, it is the site's port on the host this page was
    opened with: the server PC reaches that without the router looping back to the public name, on the server's own port
    (a router's port in the address answers nothing there)."""
    if request.headers.get("X-Forwarded-Host"):
        return ""
    port = re.search(r":\d+$", PUBLIC_HOST)
    own = own_port()
    return "http://" + re.sub(r":\d+$", "", request.host) + (f":{own}" if own else port.group(0) if port else "")


@app.context_processor
def template_globals():
    health = server_health()
    return {"csrf": session.get("csrf", ""), "is_signed_in": auth.signed_in(), "public_host": PUBLIC_HOST, "public_url": public_url(),
            "max_upload": songs.MAX_PACKAGE, "max_backup": MAX_BACKUP,
            "server_ok": bool(health and health.get("ok")), "server_problem": server_problem(health),
            "server_waiting": waiting_for_files(health),
            # Who is signed in, for the bar, and the server's patch, for the footer (the health answer has it).
            "who": str(session.get("who", "")) if auth.signed_in() else "", "who_owner": session.get("stamp") == "owner",
            "patch": (health or {}).get("patch") or "",
            # The version by the wordmark, without the commit after its first dash (the Server page has the whole).
            "mark_version": (os.environ.get("OPENDMTQ_VERSION") or "").strip().split("-", 1)[0],
            "t": t, "tp": tp, "lang": lang(),
            # On the server PC itself (a host install, the Windows bundle): the pages can import from its folders, through
            # the setup's first step (admin/setup.py).
            "host_install": setup.HOST_INSTALL,
            # On Kubernetes: nothing on these pages starts or stops the server's parts.
            "kubernetes": setup.IN_KUBERNETES,
            "app_name_html": app_name_html, "device_words": logs.device_words,
            # The keyboard's mark before a score a keyboard play made (the dashboard's plays, the Plays tab).
            "keys_mark": keys_mark}


def read_text(raw):
    """A text of the database as these pages and the API read it: UTF-8, with any byte that is no part of it read as
    U+FFFD. A player's name in an older server's database can hold such bytes (the game stored what the phone sent), and
    Python's strict reading would stop every page and answer that reads it ("Could not decode to UTF-8")."""
    return raw.decode("utf-8", "replace")


# Every way the database can fail a statement: SQLite's own errors (the SQLite files these pages open themselves: a
# backup's snapshot, its checks) and the data layer's, which carries every backend's (DbError, with its kind).
DB_ERRORS = (sqlite3.Error, DbError)

# The schema (server/schema/schema.json), loaded once for every connection of this process: the network databases' change
# number and the rewriter's keys read it, and a backup's snapshot is made from it. None where its file is not there.
_schema = []


def schema():
    """The schema this process's connections render with, loaded at the first need (None without its file)."""
    if not _schema:
        try:
            _schema.append(db_schema.Schema.load())
        except (OSError, ValueError):
            _schema.append(None)
    return _schema[0]


def database_settings():
    """The server's database as this service reaches it: DATABASE_URL and the rest from this process's environment, as the
    game server's PHP layer reads them (the host program and the Windows zip hand .env's to it), else the SQLite file DB
    names (OPENDMTQ_DB), as before 0.12.0. A DATABASE_URL that names nothing a server can open is a database that cannot be
    reached (DbError, kind connect), which every page says in its own words."""
    env = {name: os.environ[name] for name in db_settings.NAMES if name in os.environ}
    # The file these pages were given (their tests' own too): it counts only where DATABASE_URL names no other database.
    env["OPENDMTQ_DB"] = DB
    try:
        return db_settings.parse_env(env)
    except db_settings.SettingsError as e:
        raise DbError(str(e), kind="connect", why=getattr(e, "why", None) or "other") from e


# This process's connections, one pool per database (a test, or a move, names another): at most eight out at once,
# gunicorn's and waitress's threads.
_pools = {}
_pools_lock = threading.Lock()


def pool(settings=None):
    """The pool of this process's connections to settings' database (the server's by default)."""
    s = settings or database_settings()
    # What tells two databases apart: a password changed in .env is another pool, and the old one's connections go idle.
    key = (s.dialect, s.path, s.host, s.port, s.name, s.user, s.password, s.tls, s.ca, s.cert, s.key)
    with _pools_lock:
        found = _pools.get(key)
        if found is None:
            # A request's handle: the statement's time limit of a request applies, the admin role names it.
            found = _pools[key] = dbm.Pool(s, "admin", schema=schema())
        return found


def db():
    """A handle on the server's database for a with block (with db() as con:), on every backend: one of this process's
    pooled connections on MySQL, MariaDB and PostgreSQL, given back at the block's end (rolled back first if it left a
    transaction open); on SQLite the file opened for the block and closed at its end, as before (a restore that sets a
    damaged file aside, or swaps one in, finds no connection still holding the old one). An existing SQLite file only: a
    page asked for while the database is away must not leave an empty one in its place, which would then be taken for the
    database, and backed up as it. Each statement on its own is committed as it runs; a change of several statements is
    one con.write(guard, work)."""
    return pool().connection()


# What the songs' changes, the builder's lease and the worker reach the database through in this process (shared.py): these
# pages' own handle, which follows the settings their tests change too.
shared.opener = db


class OneShot:
    """A stand-in for a handle whose every statement runs on a connection of its own (db()), given back at once: for what
    keeps a way to the database for long (the cache's look at the database's id, once a minute)."""

    @property
    def dialect(self):
        return database_settings().dialect

    def value(self, text, params=(), default=None):
        with db() as con:
            return con.value(text, params, default)

    def rows(self, text, params=()):
        with db() as con:
            return con.rows(text, params)


# The one this process hands out (the cache keeps it from its first use).
ONE_SHOT = OneShot()

# The last answer of the game server's health check: (time, answer or None). Every page's header
# shows it, so it is asked at most every HEALTH_TTL seconds; the dashboard always asks.
_health = (0.0, None)
HEALTH_TTL = 15


def server_health(fresh=False):
    global _health
    if fresh or time.time() - _health[0] > HEALTH_TTL:
        try:
            with urllib.request.urlopen(f"{SERVER_URL}/opendmtq/health.php", timeout=3) as r:
                _health = (time.time(), json.load(r))
        except urllib.error.HTTPError as e:
            # A 503 from the health page is an answer: the server runs and says what is wrong in the body.
            try:
                _health = (time.time(), json.load(e))
            except ValueError:
                _health = (time.time(), None)
            finally:
                e.close()
        except (OSError, ValueError):
            _health = (time.time(), None)
    return _health[1]


def server_problem(health):
    """What a server that answers says is wrong, in the page's words; None when it is well or does not answer."""
    if not health or health.get("ok"):
        return None
    if not health.get("database"):
        return t("health.no_db")
    if health.get("writable") is False:
        return t("health.read_only")
    if health.get("game_data") is False:
        return t("health.no_game_data")
    return t("health.other")


def waiting_for_files(health):
    """True when the game server answers and lacks only the game's files: a server being set up, not a broken one. The
    pages then point to the setup's first step instead of raising the alarm."""
    return (bool(health) and not health.get("ok") and health.get("game_data") is False and bool(health.get("database"))
            and health.get("writable") is not False)


def safe_name(name, folder, suffix):
    """A plain file name inside folder, or 404. Only the letters, digits and signs the names made here have (backups and
    builds alike): no separator of any system (a backslash and a drive's colon lead out of the folder on Windows), no
    leading dot and no "..", so that a name always stays in folder."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name or "") or name.startswith(".") or ".." in name or not name.endswith(suffix):
        abort(404)
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        abort(404)
    return path


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            # One decimal, without a trailing ".0" (300 MB, 84.5 MB).
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f}".removesuffix(".0") + f" {unit}"
        n /= 1024

app.jinja_env.filters["human"] = human

# A command's placeholders, where the pages show a command for the owner to type: in the page's language (<주소> on a
# Korean page); the API's commands keep them as they are.
PLACEHOLDER_WORDS = {"address": "ph.address", "name": "ph.name", "port": "ph.port", "folder": "ph.folder",
                     "chart": "ph.chart", "user": "ph.user", "secret": "ph.secret", "password": "ph.password",
                     "file": "ph.file"}
PLACEHOLDER = re.compile(r"<(" + "|".join(PLACEHOLDER_WORDS) + r")>")


def placeholders(text):
    """text, a command, with its placeholders in the page's words (ph.*). Words the page made already (Markup) as they are."""
    if isinstance(text, Markup):
        return text
    return PLACEHOLDER.sub(lambda m: f"<{tp(PLACEHOLDER_WORDS[m.group(1)])}>", str(text))


app.jinja_env.filters["placeholders"] = placeholders


def private_file(path, encoding=None):
    """A new file at path, readable by this user only (backups hold the signing key; .env the passwords): open for
    bytes, or for text in encoding when given."""
    # Binary on Windows too, where files open as text unless told: the text wrapper does its own line ends.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    # O_CREAT's mode only applies to a new file; one being replaced is narrowed too (Windows has no such modes:
    # there the file is as private as the folder it is in).
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    return os.fdopen(fd, "w", encoding=encoding) if encoding else os.fdopen(fd, "wb")


def discard_body():
    """Reads what is left of a refused upload. Through the game server, an answer sent while the body
    is still coming ends in a closed connection, which Apache turns into a 502, instead of the page
    that says why. Only for those who signed in (guard() answers everyone else first, without reading)."""
    stream = request.environ.get("wsgi.input")
    left = MAX_DISCARD
    try:
        while stream and left > 0:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                break
            left -= len(chunk)
    except OSError:
        # The sender gave up: nobody is left to answer anyway.
        pass


@app.errorhandler(413)
def too_large(_err):
    # The API: in its own words, the rest of the body read first only for a caller whose token passed (as for a page).
    if in_api():
        if g.get("api_token"):
            discard_body()
        return json_error(413, "too_large", plain(t("err.too_large", max=human(request.max_content_length))))
    # The upload pages check the size before sending; this catches the rest.
    if request.endpoint == "login":
        return tp("err.too_large_signin"), 413
    discard_body()
    flash(t("err.too_large", max=human(request.max_content_length)), "bad")
    return redirect(request.path)


def why(e):
    """A failure in the page's words. What it says exactly goes to the log: the system's text is English, and of
    little use on a phone."""
    app.logger.warning("admin: %s: %s", e.__class__.__name__, e)
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return tp("err.disk_full")
    # SQLite's own word for it (SQLITE_FULL, 13): a database copy that the disk could not hold, a backup's snapshot of it
    # beside the backups among them. The data layer carries SQLite's code as its own.
    if isinstance(e, sqlite3.Error) and (getattr(e, "sqlite_errorcode", None) == 13 or "disk is full" in str(e)):
        return tp("err.disk_full")
    if isinstance(e, DbError) and ((not e.state and isinstance(e.code, int) and e.code & 0xFF == 13)
                                   or "disk is full" in str(e)):
        return tp("err.disk_full")
    if isinstance(e, sqlite3.OperationalError) and "locked" in str(e):
        return tp("err.db_busy")
    # Another writer held the database past every try (SQLite's busy file, a network database's lock wait or deadlock).
    if isinstance(e, DbError) and e.kind in ("busy", "lock_wait", "deadlock", "serialization"):
        return tp("err.db_busy")
    if isinstance(e, (tarfile.TarError, EOFError, zlib.error)):
        return tp("err.bad_archive")
    return tp("err.see_log")


@app.errorhandler(sqlite3.Error)
@app.errorhandler(DbError)
def database_failed(e):
    # The database is missing, damaged, not this game's, or (a network one) cannot be reached. The dashboard and the
    # backups stay reachable from here.
    if isinstance(e, DbError) and e.kind == "moved":
        # A write in the moment between a move's last copy and the restart on the new database: refused (nothing written
        # then would reach it), said as what it is, never as a damaged database.
        app.logger.info("a write on %s waits for the restart on the new database", request.path)
        if in_api():
            return json_error(503, "database_moving", plain(t("db.moving_api")))
        # Not saved, said so; the restart's wait follows the server starting again (these pages start again with it),
        # then goes back where the person was, to send it again there (a form's page; the page itself for a look).
        from . import setup
        # By its path: behind the server's own proxy this service sees another host than the browser's address.
        if request.method == "GET":
            back = request.full_path.rstrip("?")
        else:
            ref = urllib.parse.urlsplit(request.referrer or "")
            back = ref.path + (f"?{ref.query}" if ref.query else "")
        if not back.startswith(BASE + "/"):
            back = url_for("dashboard")
        return render_template("moving_now.html", ping=url_for("setup_ping"), instance=setup.STARTED, back=back), 503
    app.logger.exception("database failure on %s", request.path)
    text = database_words(e)
    if in_api():
        return json_error(503, "database_unavailable", plain(text))
    return render_template("error.html", title=t("err.db_title"), text=text), 503


def database_words(e=None):
    """What the pages and the API say of a database that cannot be read (e: what failed, when known): of one on a server
    why it cannot be used and what changes how it is reached; of SQLite's file, or one that answers, that it is missing or
    damaged."""
    from . import database_card
    return database_card.away_words(e if isinstance(e, DbError) and e.why else None) or t("err.db_text")


@app.errorhandler(500)
def internal_error(_err):
    if in_api():
        return json_error(500, "internal_error", plain(t("err.text")))
    return render_template("error.html", title=t("err.title"), text=t("err.text")), 500


@app.errorhandler(405)
def wrong_method(err):
    # The API: which methods the address has, as HTTP says (the Allow header).
    if in_api():
        allowed = ", ".join(sorted(m for m in (getattr(err, "valid_methods", None) or []) if m not in ("HEAD", "OPTIONS")))
        return json_error(405, "method_not_allowed", f"This address takes {allowed or 'other methods'}.", {"Allow": allowed})
    # An address for a form's button, opened as a page (from the history, or typed): the same page, with the way back.
    return render_template("notfound.html"), 405


@app.errorhandler(404)
def not_found(err):
    # The API: a route it does not have, or a thing it does not know (abort(404) where a file is not there).
    if in_api():
        return json_error(404, "not_found", "There is nothing at this address.")
    # An address that leads nowhere gets the admin's own page (styled, readable on a phone), with the
    # way back. Visitors who are not signed in never get here: guard() sends them to the sign-in page.
    return render_template("notfound.html"), 404


@app.errorhandler(400)
def bad_request(err):
    # A body that cannot be read (a broken upload): the API says so in its own shape; a page keeps Flask's own answer.
    if in_api():
        return json_error(400, "bad_request", "The request could not be read.")
    return err


def ago(when):
    """How long ago a moment was, as the portal says it."""
    d = int(time.time() - when)
    for unit, key in ((86400 * 30, "ago.mo"), (86400, "ago.d"), (3600, "ago.h"), (60, "ago.min")):
        if d >= unit:
            return tp(key, n=d // unit)
    return tp("ago.now")


def settings():
    """The console's own settings (SETTING_NAMES, one ServerState row each): a daily backup is on unless turned off. What
    the database cannot say (it is away) is each setting's default, as a file that could not be read was."""
    out = dict(SETTING_DEFAULTS)
    try:
        with db() as con:
            out.update(shared.values(con, SETTING_NAMES))
    except DB_ERRORS:
        pass
    return out


class SettingsNotKept(OSError):
    """The console's settings could not be kept: the database could not take them. An OSError, as the settings' file
    that could not be written was, so that every caller says it in the words it had for that."""


def save_settings(**changes):
    """Keeps each setting given, its own row each: two changes of two settings at once on two replicas keep both. Raises
    SettingsNotKept when the database cannot keep them."""
    try:
        with db() as con:
            for name, kept in changes.items():
                shared.put_value(con, name, kept)
    except DB_ERRORS as e:
        raise SettingsNotKept(f"the settings could not be kept: {e}") from e


# The record of changes (the Logs page's third tab). Written where a change has really happened, not guessed afterwards from
# the answer: a refused form, a failed upload or a question back to the owner also come back as a page or a redirect.
def acting_who():
    """Who acts in this request, as the log of changes names them: the admin signed in, or through the API the admin whose
    token it was, with the token's name (api.py sets api_who)."""
    if in_api():
        return g.get("api_who", "")
    return str(session.get("who", "")) if session.get("ok") else ""


# The most of one change's words that is kept.
TARGET_MOST = 100


def changed(what, target="", **extra):
    """Notes a change that has happened, at the end of the request: what is the page and the form's action, target the words
    for who or what it was about, as they are now. No values beyond those: no passwords, no messages. Through the API the
    same page and action, by the admin whose token it was. In a form's job, after its request has ended, at once, by
    whoever sent the form (acting_as). extra: a change of a player's game state names the player (player, their number)
    and its values before and after (before, after; item for an item), which the player's page lists."""
    if not has_request_context():
        note_change(what, target[:TARGET_MOST], getattr(_acting, "who", None) or "", extra)
        return
    g.changes = getattr(g, "changes", []) + [(what, target[:TARGET_MOST], acting_who(), extra)]


def note_change(what, target, who, extra):
    """One change into the record of changes (AuditLog, insights.audit_note), never in the way of the change itself: a
    database that cannot take it loses the line, as a log file that could not be written did."""
    try:
        with db() as con:
            insights.audit_note(con, what, target, who=who, extra=extra)
    except DB_ERRORS as e:
        app.logger.warning("the record of changes could not take %s: %s", what, e)


@app.after_request
def note_changes(response):
    for what, target, who, extra in getattr(g, "changes", []):
        note_change(what, target, who, extra)
    return response


# ------------------------------------------------------------------------------------------------ this service's start

# What this service does at its start once the database is ready for it (the owner's account for the site, the
# maintenance notice's address): each a function that returns True once it is done, tried again at the next request until
# then (a database that comes up after this service, or is being prepared).
_start_work = []
_start_lock = threading.Lock()


def at_start(work):
    """Registers work (no arguments, True when done) for this service's start (run_start_work)."""
    _start_work.append(work)
    return work


def run_start_work():
    """Each piece of the start's work not done yet, once; costs a look at an empty list once all is done."""
    if not _start_work:
        return
    # One thread at a time: two requests at the start must not both write the owner's account.
    if not _start_lock.acquire(blocking=False):
        return
    try:
        for work in list(_start_work):
            try:
                done = work()
            except Exception:  # noqa: BLE001 - a piece that failed is tried again; the next one is still done now
                app.logger.exception("the start's work %s failed", getattr(work, "__name__", work))
                done = False
            if done:
                _start_work.remove(work)
    finally:
        _start_lock.release()


@app.before_request
def start_work_left():
    """What the start could not do yet (the database was away or being prepared), at the first requests after."""
    if _start_work and _prepared.is_set():
        run_start_work()


def repoint_maintenance():
    """A notice that is on points players at noti.html on the server's address; after an address change it must point at
    the new one (its change's number read from the database: the start's work, once the database is there)."""
    try:
        on, message = songs.maintenance()
        if on and PUBLIC_HOST:
            songs.set_maintenance(True, message, PUBLIC_HOST)
    except OSError:
        return True
    except DB_ERRORS:
        # The database not there yet: the next request tries again.
        return False
    return True


at_start(repoint_maintenance)


# The program that prepares the database: the migrations' runner, in PHP, which every part runs at its start
# under the lock the whole database shares (the first one migrates, the others wait and find nothing to do).
def setup_db_command():
    """php and setup-db.php as this install has them: OPENDMTQ_PHP (the host program and the Windows zip name their own),
    else php on the PATH; OPENDMTQ_SETUP_DB, else game/bin/setup-db.php in OPENDMTQ_APP (the images' /opt/opendmtq), else
    the repository's server/game/bin/setup-db.php beside these tools. None where either cannot be found."""
    php = os.environ.get("OPENDMTQ_PHP") or shutil.which("php")
    script = os.environ.get("OPENDMTQ_SETUP_DB", "")
    if not script:
        app_dir = os.environ.get("OPENDMTQ_APP", "")
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "server")
        for folder in ([app_dir] if app_dir else []) + [here]:
            candidate = os.path.join(folder, "game", "bin", "setup-db.php")
            if os.path.isfile(candidate):
                script = os.path.normpath(candidate)
                break
    if not php or not script or not os.path.isfile(script):
        return None
    return [php, script]


def setup_db(*args, settings=None, timeout=None):
    """Runs setup-db.php with args (--migrate-only, --snapshot FILE, --maintenance) on the server's database (settings':
    their DATABASE_URL for a network one, or the SQLite file named), as the server's own start runs it: (exit status, what
    it said). (None, why) where PHP or the program cannot be found."""
    command = setup_db_command()
    if command is None:
        return None, "PHP's command line or setup-db.php is not there"
    env = dict(os.environ)
    s = settings or database_settings()
    if s.dialect != "sqlite":
        # The network database as the settings name it (DATABASE_URL with its password as the URL's, never on the
        # command line where another user of the machine could read it).
        env["DATABASE_URL"] = s.url
        if s.password:
            env["DATABASE_PASSWORD"] = s.password
    elif "--snapshot" not in args:
        # The server's own SQLite file: named, as the server's start names it (a test's file too).
        env.pop("DATABASE_URL", None)
        args = (s.path,) + tuple(args)
    try:
        done = subprocess.run(command + list(args), env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    return done.returncode, (done.stdout + done.stderr).strip()


# Set once this service's look at the database's version at its start has ended (the migrations run, waited for, or
# left to the server): the readiness answers "being prepared" until then.
_prepared = threading.Event()
# What that look found: None while it runs, else (ready, why) for the readiness.
_prepared_how = [None]


def prepare_database():
    """The database brought to this release's schema at this service's start: setup-db.php --migrate-only,
    which waits for another part that migrates at the same moment. On SQLite only when the file is there (the server's
    start makes a new one, as before: these pages never make the database). Then the start's work (at_start)."""
    try:
        s = database_settings()
        if s.dialect == "sqlite" and not os.path.isfile(s.path):
            _prepared_how[0] = (False, "database")
        elif os.environ.get("OPENDMTQ_MIGRATE", "") == "no":
            # Another part migrates (the Helm chart's Job): this service only waits for the version.
            _prepared_how[0] = (True, "")
        else:
            code, said = setup_db("--migrate-only", settings=s)
            if code is None:
                # No PHP here: the server's own start prepares the database.
                app.logger.info("database: %s; the server's start prepares it", said)
            elif code != 0:
                app.logger.warning("database: setup-db.php: %s", said)
            _prepared_how[0] = (code in (0, None), "" if code in (0, None) else ("schema_ahead" if code == 4 else "database"))
    except Exception as e:  # noqa: BLE001 - the readiness says so, and the pages say the database is away
        app.logger.warning("database: %s", e)
        _prepared_how[0] = (False, "database")
    finally:
        _prepared.set()
    run_start_work()


def start_prepare():
    """prepare_database() in a thread of its own, so that this service answers at once (its readiness says it is being
    prepared meanwhile); OPENDMTQ_MIGRATE=no leaves the migrations to another part. OPENDMTQ_PREPARE=no: a command that uses
    these pages' code beside the server (opendmtq_tools/restore.py) does no start's work of the server's."""
    if os.environ.get("OPENDMTQ_PREPARE") == "no":
        return
    threading.Thread(target=prepare_database, name="prepare-database", daemon=True).start()


# The modules these helpers call, last: they take the names above from this module as it now stands.
from . import auth, logs, setup  # noqa: E402
