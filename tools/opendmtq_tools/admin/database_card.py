"""The Settings card's Database group: which database the server keeps its
data in, as rows (its kind and version, where it is, its password's source, its encryption, the authority and client
certificate in use with their subject, end and fingerprint, its time limits, its size with the plays and players it
holds), its state, a test of it or of another, a change of how the same database is reached (its password, encryption,
certificates, time limits: tested, written to .env, and the server started again on it), and a move to another
database (a job: the target tested, this server's data checked, the maintenance notice on, the target prepared, every
table copied and both databases compared, the switch in .env, the restart, and the notice on the page it lands back on).
Changes are made where these pages keep .env (a host install, the Windows bundle); elsewhere the group names the
command that makes them (./opendmtq db set and db move; helm upgrade). Each action has its API route (the handlers
below) and its command line twin (cli/opendmtq_cli/db.py).
"""

import contextlib
import errno
import json
import math
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.parse

from .. import shared
from ..data import db as dbm
from ..data import move as data_move
from ..data import schema as data_schema
from ..data import settings as data_settings
from markupsafe import Markup

from . import api, core, insights, jobs, lifecycle, logs, settings, setup
from .core import Refused, changed, t, tp

# How the kinds are named (db.kind_server's {kind}), and the oldest version of each that the server works with.
KINDS = {"sqlite": "SQLite", "mysql": "MySQL", "mariadb": "MariaDB", "pgsql": "PostgreSQL"}
OLDEST = {"mysql": "MySQL 8.4", "mariadb": "MariaDB 10.11", "pgsql": "PostgreSQL 14"}
# The settings of the server's database, as .env and the environment name them (data/settings.py NAMES).
KEYS = ("DATABASE_URL", "DATABASE_PASSWORD", "DATABASE_PASSWORD_FILE", "DATABASE_PERSISTENT", "DATABASE_KEY_PASSWORD",
        "DATABASE_KEY_PASSWORD_FILE")
# The encryption modes in the order a person reads them (from none to the most), with their words; prefer is the default.
TLS_WORDS = {"off": "db.tls_off", "prefer": "db.tls_prefer", "on": "db.tls_on", "verify": "db.tls_verify"}
TLS_DEFAULT = "prefer"
# The time limits' defaults (data/settings.py DbSettings): an option equal to its default is not written in the address.
DEFAULT_TIMEOUTS = {"connect_timeout": 5, "lock_timeout": 5, "statement_timeout": 30}
# The game player the server's own check plays as (core.CHECK_UDID): no player.
CHECK_UDID = "opendmtq-check"
# Rows a move copies a second, for the time its question names (A.8: 198,273 rows in about 2 to 4 s a step; a move is a
# snapshot, a load and two dumps).
ROWS_A_SECOND = 20000
# How many rounds a move's copy takes at most (copy_rounds): the first, of every table while the server runs, then the
# tables whose rows changed meanwhile (a game left open signs in and goes on air while the maintenance notice keeps songs
# from starting), under the hold, where one round is enough; one more for what still changed, before it stops.
COPY_ROUNDS = 3
# How long after a move's or a change's last step the restart is asked for: the page following it sees it end first.
RESTART_AFTER = 3.0
# How long a move holds the source's writes back after its last copy at most, waiting for the restart that ends this
# process: a restart that never comes lets them go then (hold_writes).
HOLD_LIMIT = 300.0
# How many times the hold tries to take the source's write guard, each try waiting the source's own time limit for the
# writers that hold it then.
HOLD_TRIES = 6
# The API's error for a target that cannot take this server's data, by the test's reason (docs/api.md has the codes); any
# other reason (it did not answer, its certificate, its client certificate) is db_unreachable.
API_CODES = {"login": "db_login", "login_cert": "db_login", "privileges": "db_privileges", "no_access": "db_privileges",
             "public": "db_privileges", "old": "db_version", "newer": "db_newer", "read_only": "db_read_only",
             "other_data": "db_other_data", "in_use": "db_in_use", "same": "same_database"}
# ServerState's row a move leaves in the new database for the page it lands on: where from, where to, whether the
# maintenance notice was on before, and whether the page has said it.
MOVE_ROW = "db_move"


# ------------------------------------------------------------------------------------------------ the words

def why_words(why, detail="", where=None):
    """A connection's or a target's reason in the page's words (db.why_*; the reasons the data layers give). where: what
    the words name ({"address", "host", "name", "seconds", "dialect", "kind", "version", "v"})."""
    w = dict(where or {})
    simple = {"login": "db.why_login", "login_cert": "db.why_login_cert", "privileges": "db.why_privileges",
              "public": "db.why_public",
              "certificate": "db.why_certificate", "tls_needed": "db.why_tls_needed", "no_tls": "db.why_no_tls",
              "no_schema": "db.why_no_schema", "ca": "db.why_ca", "client_cert": "db.why_client_cert",
              "client_cert_refused": "db.why_client_cert_refused", "client_cert_needed": "db.why_client_cert_needed",
              "driver": "db.why_driver", "other_data": "db.why_other_data", "read_only": "db.why_read_only",
              "password_file": "db.why_password_file", "key_password_file": "db.why_key_password_file",
              "same": "db.why_same", "another": "db.why_another", "busy": "db.why_busy", "no_php": "db.why_no_php",
              "in_use": "db.why_in_use"}
    if why in simple:
        return t(simple[why])
    if why == "refused":
        return t("db.why_refused", address=w.get("address", ""))
    if why == "name":
        return t("db.why_name", host=w.get("host", ""))
    if why == "timeout":
        return t("db.why_timeout", address=w.get("address", ""), s=w.get("seconds", 5))
    if why == "no_database":
        return t("db.why_no_database", name=w.get("name", ""))
    if why == "no_access":
        # MySQL's and MariaDB's 1044: no such database, or none this account may use (the server does not say which).
        return t("db.why_no_access", name=w.get("name", ""))
    if why == "old":
        return t("db.why_old", min=OLDEST.get(w.get("dialect"), ""), kind=w.get("kind", ""),
                 version=version_words(w.get("version", "")))
    if why == "newer":
        return t("db.why_newer", v=w.get("v") or detail)
    if why and why.startswith("url_"):
        return url_words(why, detail)
    return t("db.why_other", detail=(detail or why or "?")[:300])


# The address parser's reasons (data/settings.py SettingsError's why) in the page's words: its own sentence is English and
# names DATABASE_URL, which a form's fields are not.
URL_WORDS = {"url_scheme": "db.url_scheme", "url_host": "db.url_host", "url_port": "db.url_port", "url_name": "db.url_name",
             "url_option": "db.url_option", "url_value": "db.url_value", "url_cert": "db.url_cert"}


def url_words(why, detail=""):
    """An address the parser refused, in the page's words for its reason; what the owner typed that it names (an option,
    a value, a port: after the parser's last colon) as it was typed."""
    key = URL_WORDS.get(why)
    if key is None:
        return t("db.why_url", detail=detail)
    named = detail.rsplit(": ", 1)[1] if ": " in detail else ""
    return t(key, named=named)


def where_of(look):
    """What why_words() names, from a look at a database."""
    return {"address": f"{look.get('host', '')}:{look.get('port', '')}", "host": look.get("host", ""),
            "name": look.get("name") or look.get("path", ""), "seconds": (look.get("timeouts") or [5])[0],
            "dialect": look.get("dialect"), "kind": KINDS.get(look.get("dialect"), ""),
            "version": look.get("version", ""), "v": look.get("schema")}


def version_words(version):
    """A server's version as people name it, its numbers alone (the command line's version_words): MariaDB's without the
    5.5.5- its protocol puts in front and the build it puts after (10.11.19, not 5.5.5-10.11.19-MariaDB-ubu2204-log),
    PostgreSQL's without its packager's words (19.0, not 19.0 (Debian 19.0-2.pgdg13+1)); MySQL's and SQLite's as they
    are."""
    text = str(version or "")
    if text.startswith("5.5.5-"):
        text = text[len("5.5.5-"):]
    m = re.match(r"[0-9]+(?:\.[0-9]+)*", text)
    return m.group(0) if m else text


def plays_words(n):
    """Plays counted as the page says them: 1 play, 2 plays (플레이 1회), their thousands marked."""
    n = int(n or 0)
    return t("db.n_plays_one") if n == 1 else t("db.n_plays", n=f"{n:,}")


def players_words(n):
    """Players counted as the page says them: 1 player, 2 players (플레이어 1명), their thousands marked."""
    n = int(n or 0)
    return t("db.n_players_one") if n == 1 else t("db.n_players", n=f"{n:,}")


def kind_words(look):
    """The database's kind as the Kind row says it."""
    if look.get("dialect") == "sqlite":
        return t("db.kind_sqlite")
    return t("db.kind_server", kind=KINDS.get(look.get("dialect"), look.get("dialect", "")),
             version=version_words(look.get("version", "")))


def timeouts_words(timeouts):
    """The time limits as their row says them (a statement's 0 is none)."""
    connect, lock, statement = timeouts
    if not statement:
        return t("db.timeouts_value_none", connect=connect, lock=lock)
    return t("db.timeouts_value", connect=connect, lock=lock, statement=statement)


def shown(s):
    """A database as the record of changes and the command line name it: its file, or its address without the password."""
    return s.path if s.dialect == "sqlite" else s.shown()


# The ports a database's name in a sentence leaves out (each kind's own).
DEFAULT_PORTS = {"mysql": 3306, "mariadb": 3306, "pgsql": 5432}


def place_of(s):
    """What named() needs of a database, kept with a move's record: its kind, server, port, database's name and file."""
    d = s if isinstance(s, dict) else described(s)
    return {k: d.get(k) for k in ("dialect", "host", "port", "name", "path")}


def named(d):
    """A database as the pages' sentences name it, as its tile names it (its kind and its server), with the database's own
    name: "the MariaDB database odq_other on 192.168.1.20" / "192.168.1.20의 MariaDB 데이터베이스 odq_other"; the server's
    own SQLite file "the file on the server PC", another file by its path. Never an address's scheme, user, port of the
    kind's own or options. d: settings, described() or place_of() of them; a text (a move's record from before these
    names) as it is."""
    if isinstance(d, str):
        return d
    d = d if isinstance(d, dict) else described(d)
    dialect = d.get("dialect") or ""
    if dialect == "sqlite":
        path = d.get("path") or ""
        own = not path or os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(default_sqlite()))
        return t("db.named_file") if own else t("db.named_file_at", path=path)
    host = d.get("host") or ""
    port = d.get("port")
    if port and str(port) != str(DEFAULT_PORTS.get(dialect, "")):
        host = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    return t("db.named_server", kind=KINDS.get(dialect, dialect), name=d.get("name") or "", host=host)


# ------------------------------------------------------------------------------------------------ a look at it

def described(s):
    """A database's settings as the group and the API show them: never a password or a key's password, only where each
    came from."""
    return {"dialect": s.dialect, "shown": shown(s), "path": s.path, "host": s.host, "port": s.port, "name": s.name,
            "user": s.user, "tls": s.tls, "ca": s.ca, "cert": s.cert, "key": s.key, "password_from": s.password_from,
            "key_password_from": s.key_password_from, "schema_name": s.schema, "persistent": bool(s.persistent),
            "timeouts": [s.connect_timeout, s.lock_timeout, s.statement_timeout]}


def code_schema():
    """The schema's version this release's code needs (schema.json), or None where its file is not there."""
    try:
        return data_schema.Schema.load().version
    except (OSError, ValueError):
        return None


def look(s=None):
    """The server's database (or s) as the group shows it: its settings (described()), state (ok, preparing: behind this
    release's schema, newer: ahead of it, read_only, down), why it cannot be reached, its version, size, plays, players,
    schema version, and how long a look took."""
    try:
        s = s or settings.database_settings()
    except data_settings.SettingsError as e:
        return {"state": "down", "why": e.why, "detail": str(e), "dialect": "", "shown": os.environ.get("DATABASE_URL", "")}
    out = described(s)
    out.update({"state": "down", "why": None, "detail": "", "version": "", "schema": None, "code_schema": code_schema(),
                "size": None, "plays": None, "players": None, "ms": None})
    if s.dialect == "sqlite" and not os.path.isfile(s.path):
        # The server makes its file at its first start: no file is a database that is not there.
        out.update({"why": "no_database"})
        return out
    started = time.perf_counter()
    try:
        db = dbm.Database.connect(s, "admin")
    except dbm.DbError as e:
        out.update({"why": e.why or "other", "detail": str(e)})
        return out
    try:
        out["ms"] = round((time.perf_counter() - started) * 1000)
        out["dialect"] = db.dialect
        out["version"] = db.server_version
        out["schema"] = db.schema_version()
        out["size"] = db.size()
        if not db.supported():
            out.update({"state": "down", "why": "old"})
        elif out["schema"] is not None and out["code_schema"] is not None and out["schema"] > out["code_schema"]:
            out["state"] = "newer"
        elif out["schema"] is None or (out["code_schema"] is not None and out["schema"] < out["code_schema"]):
            out["state"] = "preparing"
        elif db.read_only():
            out["state"] = "read_only"
        else:
            out["state"] = "ok"
        # The figures beside the size, where the tables are there (a database not yet prepared has none).
        if out["schema"] is not None:
            for key, statement, params in (("plays", "SELECT COUNT(*) FROM PlayLog", ()),
                                           ("players", "SELECT COUNT(*) FROM Member WHERE udid IS NOT ?", (CHECK_UDID,))):
                try:
                    out[key] = int(db.value(statement, params) or 0)
                except dbm.DbError:
                    out[key] = None
    except dbm.DbError as e:
        out.update({"state": "down", "why": e.why or e.kind or "other", "detail": str(e)})
    finally:
        db.close()
    return out


def away_words(e=None):
    """What the pages say where the server's database cannot be used (e: the connection's error, else asked now): of a
    network database why, as its tile does, and the command that gives its server's new address; None for SQLite's file, or
    where it answers."""
    try:
        s = settings.database_settings()
    except data_settings.SettingsError:
        return None
    if s.dialect == "sqlite":
        return None
    where = described(s)
    reason, detail = getattr(e, "why", None), str(e or "")
    if reason is None:
        seen = look(s)
        if seen["state"] != "down":
            return None
        where, reason, detail = seen, seen.get("why"), seen.get("detail", "")
    words = t("db.test_failed", why=why_words(reason, detail, where_of(where))) + Markup(". ")
    return words + (t("db.away_k8s") if settings.install_kind() == "kubernetes" else
                    t("db.away_set", command=tp("db.away_command", cli=settings.command_line())))


def state_words(look_):
    """The heading's line of state, and its lamp."""
    state = look_.get("state")
    if state == "ok":
        return t("db.state_ok"), "on"
    if state == "preparing":
        return t("db.state_preparing"), "wait"
    if state == "read_only":
        return t("db.state_read_only"), "bad"
    if state == "newer":
        return t("db.state_newer", v=look_.get("schema")), "bad"
    return t("db.state_down", why=why_words(look_.get("why"), look_.get("detail", ""), where_of(look_))), "bad"


def move_minutes(look_):
    """About how long a move of this database takes, in the words of the move's question ({time})."""
    rows = (look_.get("plays") or 0) + 3 * (look_.get("players") or 0) + 5000
    minutes = math.ceil(rows * 3 / ROWS_A_SECOND / 60)
    return tp("db.time_one") if minutes <= 1 else tp("db.time_n", n=minutes)


# ------------------------------------------------------------------------------------------------ the overview and the flow

# The form's kinds (the move's kind cards) by the dialect a database answers as: MySQL and MariaDB are one kind there.
FORM_KINDS = {"sqlite": "sqlite", "mysql": "mysql", "mariadb": "mysql", "pgsql": "pgsql"}
# The connection check's items in the order a connection goes through them, each with the reasons that stop it there
# (data.move.check_target's and the connection's own): the flow shows each passed, stopped there with why, or not reached.
CHECK_STEPS = (("reach", ("refused", "name", "timeout", "driver", "other", "another")),
               ("tls", ("certificate", "tls_needed", "no_tls", "ca")),
               ("login", ("login", "login_cert", "no_database", "no_access", "client_cert", "client_cert_refused",
                          "client_cert_needed", "password_file", "key_password_file")),
               ("version", ("old",)),
               # The database the server keeps its data in already (same): said where what it holds is.
               ("data", ("privileges", "public", "read_only", "other_data", "newer", "no_schema", "in_use", "same")))


def tile(look_):
    """The Database tile on the overview: one sentence of what is in use, and at most two facts that matter (its plays
    and players; its encryption where it is reached over the network)."""
    dialect = look_.get("dialect")
    size = core.human(look_["size"]) if look_.get("size") is not None else ""
    if dialect == "sqlite":
        sentence = t("db.tile_sqlite", size=size) if size else t("db.kind_sqlite")
    elif dialect:
        sentence = t("db.tile_server", kind=kind_words(look_) if look_.get("version") else KINDS.get(dialect, ""),
                     host=look_.get("host") or look_.get("shown", ""))
    else:
        sentence = look_.get("shown", "")
    facts = []
    if look_.get("plays") is not None and look_.get("players") is not None:
        facts.append(t("db.fact_plays", plays=plays_words(look_["plays"]), players=players_words(look_["players"])))
    if dialect not in (None, "", "sqlite"):
        facts.append(t("db.fact_tls", mode=t(TLS_WORDS.get(look_.get("tls"), "db.tls_prefer"))))
    return {"sentence": sentence, "facts": facts[:2]}


def current_of(look_):
    """What the flows start from: the database's kind as the form names it, its address, name and user (never its
    password), so that the move's fields start where the database is and the change knows the same one."""
    return {"kind": FORM_KINDS.get(look_.get("dialect"), "mysql"), "host": look_.get("host") or "",
            "port": look_.get("port") or "", "name": look_.get("name") or "", "user": look_.get("user") or "",
            "file": look_.get("path") or "", "size": core.human(look_["size"]) if look_.get("size") is not None else ""}


def checklist(out, target_look, own=False):
    """A test's answer as the flow's check shows it, item by item: [{"key", "label", "state": ok | ask | bad | skip,
    "note"}]. Each item before the one the reason stops at passed; that one says why in the page's words; the rest were
    not reached. A SQLite file has its version and what is there alone. own: the server's own database reached another
    way (the change), whose data is this server's; elsewhere another server's data there is asked about (ask) before a
    move replaces it."""
    why = out.get("why")
    sqlite = (out.get("dialect") or target_look.get("dialect")) == "sqlite"
    steps = [s for s in CHECK_STEPS if not sqlite or s[0] in ("version", "data")]
    if out.get("ok"):
        stop = None
    else:
        stop = next((i for i, (_, reasons) in enumerate(steps) if why in reasons), None)
        if stop is None:
            # A reason the steps do not name (an address the layer refuses, say): the first item says it.
            stop = 0
    facts = {
        "reach": t("db.check_ms", ms=out.get("ms")) if out.get("ms") is not None else "",
        "tls": t(TLS_WORDS.get(target_look.get("tls"), "db.tls_prefer")),
        "login": t("db.check_as", user=target_look.get("user")) if target_look.get("user") else "",
        "version": " ".join(x for x in (KINDS.get(out.get("dialect"), ""), version_words(out.get("version") or "")) if x),
        "data": (t("db.check_own") if own else t("db.check_file_kept") if sqlite and out.get("has_data")
                 else t("db.check_file") if sqlite else holds_words(out.get("holds") or {}) if out.get("has_data")
                 else t("db.check_own_copy") if out.get("own") else t("db.check_empty")),
    }
    items = []
    for i, (key, _) in enumerate(steps):
        # Where the check stopped at encryption or a certificate, its step offers the certificates' (certs).
        certs = stop is not None and i == stop and why in CERT_REASONS
        if why == "same" and i < stop and out.get("ms") is None:
            # The database the server keeps its data in already, by its settings: refused before any connection, so
            # nothing before it was checked (its kind and version neither: an address may name MariaDB as mysql://).
            state, note = "skip", ""
        elif stop is None or i < stop:
            # Another server's data where a move goes: passed, and asked about before the move replaces it.
            asked = key == "data" and out.get("has_data") and not own and not sqlite
            state, note = "ask" if asked else "ok", facts[key]
        elif i == stop:
            state, note = "bad", why_words(why, out.get("detail", ""), where_of(dict(target_look, **{
                k: v for k, v in out.items() if k in ("version", "dialect")})))
        else:
            state, note = "skip", ""
        items.append({"key": key, "label": t(CHECK_LABELS[key]), "state": state, "note": str(note), "certs": certs})
    return items


def holds_words(holds):
    """Another server's data where a move goes, as the check's item says it: its players and plays where it has them."""
    if holds.get("players") or holds.get("plays"):
        return t("db.check_has_data_n", players=players_words(holds.get("players")), plays=plays_words(holds.get("plays")))
    return t("db.check_has_data")


# The reasons a check stops for that the certificates' step can change (its encryption's mode, an authority, a client
# certificate): only after these does the check offer that step (set.give_certs).
CERT_REASONS = ("certificate", "tls_needed", "no_tls", "ca", "client_cert", "client_cert_refused", "client_cert_needed",
                "login_cert")

# The check items' names (db.check_*), shared with the cache's.
CHECK_LABELS = {"reach": "db.check_reach", "tls": "db.check_tls", "login": "db.check_login", "version": "db.check_version",
                "data": "db.check_data"}


# ------------------------------------------------------------------------------------------------ the group

def commands():
    """The commands that change the database where these pages do not: the install's command line, or the
    Helm chart's values on Kubernetes."""
    kind = settings.install_kind()
    if kind == "kubernetes":
        release, ns = lifecycle.kube_names()
        return [f"helm upgrade {release} <chart> -n {ns} --reuse-values --set database.driver=<mysql|mariadb|postgres> "
                "--set database.host=<address> --set database.name=<name> --set database.user=<user> "
                "--set database.existingSecret=<secret>"]
    cli = settings.command_line()
    return [f"{cli} db move <address>", f"{cli} db set <address>"]


def setup_ways():
    """The first setup's ways to another database where these pages do not keep its settings, each named by what it is
    for: Docker Compose's move to a database server of the owner's and its own MariaDB and PostgreSQL beside the server
    (db use), the chart's values on Kubernetes, else (a setting the environment fixes) the move. [(words, command)]."""
    kind = settings.install_kind()
    if kind == "kubernetes":
        return [(t("db.way_helm"), commands()[0])]
    cli = settings.command_line()
    ways = [(t("db.way_server"), f"{cli} db move <address>")]
    if kind == "docker":
        # Docker Compose's own, in a container beside the server's (db use: the password made, the data moved there).
        ways += [(t("db.way_mariadb"), f"{cli} db use mariadb"), (t("db.way_postgres"), f"{cli} db use postgres")]
    return ways


def view():
    """The Database group as the card shows it: the look, the heading's state and lamp, its rows (label, value, where it
    comes from), and what the pages offer here (the change and the move, or the commands)."""
    file_values = settings.env_file_values()
    look_ = look()
    words, lamp = state_words(look_)
    url_source = settings.outer_source("DATABASE_URL", file_values) or "default"
    rows = []

    def row(label, value, source=url_source, note="", bad=False):
        rows.append({"label": t(label), "value": value, "source": settings.source_cell(source), "note": note,
                     "bad": bad})

    if look_.get("dialect"):
        row("db.kind", kind_words(look_) if (look_.get("version") or look_.get("dialect") == "sqlite")
            else KINDS.get(look_.get("dialect"), ""))
        row("db.where", look_.get("shown", ""))
    if look_.get("dialect") and look_.get("dialect") != "sqlite":
        # The password: set or not, and from where (never what).
        pw_from = look_.get("password_from", "")
        pw_source = {"file": settings.outer_source("DATABASE_PASSWORD_FILE", file_values),
                     "env": settings.outer_source("DATABASE_PASSWORD", file_values)}.get(pw_from) or url_source
        row("db.field_password", settings.secret_words(pw_from, os.environ.get("DATABASE_PASSWORD_FILE") or
                                                       file_values.get("DATABASE_PASSWORD_FILE", "")), pw_source)
        row("db.tls", t(TLS_WORDS.get(look_.get("tls"), "db.tls_prefer")))
        if look_.get("ca"):
            c = settings.cert_line(look_["ca"])
            row("set.row_ca", c["words"], note=c["fingerprint"], bad=c["bad"])
        if look_.get("cert"):
            c = settings.cert_line(look_["cert"])
            row("db.field_cert", c["words"], note=c["fingerprint"], bad=c["bad"])
        row("db.timeouts", timeouts_words(look_.get("timeouts") or [5, 5, 30]))
        persistent_source = settings.outer_source("DATABASE_PERSISTENT", file_values) or url_source
        row("db.persistent", t("db.persistent_yes" if look_.get("persistent") else "db.persistent_no"), persistent_source)
    if look_.get("size") is not None:
        size = core.human(look_["size"])
        if look_.get("plays") is not None and look_.get("players") is not None:
            size = t("db.size_value", size=size, plays=plays_words(look_["plays"]), players=players_words(look_["players"]))
        rows.append({"label": t("db.size"), "value": size, "source": "", "note": "", "bad": False})
    # What these pages may change here: everything of the database's when .env is theirs and the environment sets none of
    # it (it would count over .env).
    fixed = next((k for k in KEYS if settings.outer_source(k, file_values) in ("env", "helm")), None)
    here = settings.pages_write_env() and fixed is None
    where = settings.source_words(settings.outer_source(fixed, file_values) if fixed else
                                  ("helm" if settings.install_kind() == "kubernetes" else "env_file"))
    return {"look": look_, "state": words, "lamp": lamp, "rows": rows, "here": here,
            "network": look_.get("dialect") not in ("", "sqlite", None),
            "can_change": here and look_.get("dialect") not in ("", "sqlite", None),
            "by_words": t("db.by_helm") if settings.install_kind() == "kubernetes" else t("db.by_command", where=where),
            "commands": commands(), "move_time": move_minutes(look_),
            "tls_choices": [(k, t(w)) for k, w in TLS_WORDS.items()], "tls_default": TLS_DEFAULT,
            "form": form_values(look_), "tile": tile(look_), "current": current_of(look_),
            # The database as the sentences name it, and the file a move back to this PC's file goes to by default.
            "named": named(look_) if look_.get("dialect") else look_.get("shown", ""), "default_file": default_sqlite(),
            # On Kubernetes a helm upgrade to another database starts the release on it with no data: the way that keeps
            # it is a backup, the upgrade, and the restore of that backup (docs/kubernetes.md), in the sheet's steps.
            "by_backup": settings.install_kind() == "kubernetes",
            # A server with nothing of its own yet: another server's data where it moves may be used as it is (the move's
            # last step offers it), else only replaced.
            "fresh": bool(here) and nothing_of_its_own()}


def form_values(look_):
    """What the Change form shows to begin with: the database's own settings (its paths and time limits; never a
    password)."""
    timeouts = look_.get("timeouts") or [5, 5, 30]
    return {"tls": look_.get("tls") or "prefer", "ca": look_.get("ca") or "", "cert": look_.get("cert") or "",
            "key": look_.get("key") or "", "connect": timeouts[0], "lock": timeouts[1], "statement": timeouts[2],
            "persistent": "yes" if look_.get("persistent") else "no"}


# ------------------------------------------------------------------------------------------------ an address

def url_of(s, password=None):
    """DATABASE_URL for settings s: its scheme, account, address, name and every option that is not its default (tls,
    ca, cert, key, the time limits, schema), each value percent-encoded so that both parsers read it back the same.
    password: written in the address (only where it was there before); never otherwise."""
    if s.dialect == "sqlite":
        return "sqlite:" + s.path
    scheme = {"mysql": "mysql", "mariadb": "mariadb", "pgsql": "postgres"}[s.dialect]
    account = ""
    if s.user:
        account = urllib.parse.quote(s.user, safe="")
        if password:
            account += ":" + urllib.parse.quote(password, safe="")
        account += "@"
    host = f"[{s.host}]" if ":" in s.host else s.host
    url = f"{scheme}://{account}{host}:{s.port}/{urllib.parse.quote(s.name, safe='')}"
    options = []
    # A client certificate makes prefer "on" when read: written as what it is.
    if s.tls != "prefer":
        options.append(("tls", s.tls))
    for name in ("ca", "cert", "key", "schema"):
        if getattr(s, name, ""):
            options.append((name, getattr(s, name)))
    for name, default in DEFAULT_TIMEOUTS.items():
        if int(getattr(s, name)) != default:
            options.append((name, str(int(getattr(s, name)))))
    if options:
        url += "?" + "&".join(f"{k}={urllib.parse.quote(str(v), safe='/:._-~')}" for k, v in options)
    return url


def same_database(a, b):
    """True when two settings name one database: the same file, or the same server, database and schema (a mysql://
    address of a MariaDB server and a mariadb:// one of it are the same)."""
    if (a.dialect == "sqlite") != (b.dialect == "sqlite"):
        return False
    if a.dialect == "sqlite":
        return os.path.normcase(os.path.abspath(a.path)) == os.path.normcase(os.path.abspath(b.path))
    family = {"mysql": "mysql", "mariadb": "mysql", "pgsql": "pgsql"}
    return (family.get(a.dialect) == family.get(b.dialect) and a.host.lower() == b.host.lower()
            and int(a.port) == int(b.port) and a.name == b.name and (a.schema or "") == (b.schema or ""))


def seconds_field(form, name, default):
    """A time limit a form gives: whole seconds, 0 to 3600 (a statement's 0 is none); its default when empty."""
    raw = str(form.get(name) or "").strip()
    if raw == "":
        return default
    if not raw.isdigit() or int(raw) > 3600:
        raise Refused(400, "bad_field", t("db.why_url", detail=f"{name}: {raw}"))
    return int(raw)


def target_from_form(form, files, prefix="database"):
    """The database a Move form (or the API's body) names: the whole address (url), else its fields (kind, host, port,
    name, user; file for SQLite), with its encryption, authority, client certificate and key (an upload or a path on the
    server PC), the key's password, the password and the time limits. Returns (settings, password, key_password).
    Raises Refused for an address that names nothing a server can open, and for a certificate or key that is not one."""
    url = str(form.get("url") or "").strip()
    password = form.get("password") or None
    key_password = form.get("key_password") or None
    if not url:
        kind = str(form.get("kind") or "").strip()
        if kind == "sqlite":
            path = str(form.get("file") or "").strip() or default_sqlite()
            url = "sqlite:" + path
        else:
            host = str(form.get("host") or "").strip()
            port = str(form.get("port") or "").strip()
            name = str(form.get("name") or "").strip()
            user = str(form.get("user") or "").strip()
            scheme = "postgres" if kind == "pgsql" else "mysql"
            account = urllib.parse.quote(user, safe="") + "@" if user else ""
            address = f"[{host}]" if ":" in host else host
            url = f"{scheme}://{account}{address}{':' + port if port else ''}/{urllib.parse.quote(name, safe='')}"
    try:
        s = data_settings.parse(url, password=password, root=os.environ.get("OPENDMTQ_ROOT") or None,
                                key_password=key_password)
    except data_settings.SettingsError as e:
        # What is wrong with the address in the page's words (the parser's own sentence names DATABASE_URL).
        raise Refused(400, "bad_address", url_words(e.why, str(e))) from e
    if s.dialect != "sqlite":
        # The fields a whole address may leave to the form: its encryption, certificates and time limits.
        tls = str(form.get("tls") or "").strip()
        if tls in TLS_WORDS and "tls=" not in url:
            s.tls = tls
        for field in ("ca", "cert", "key"):
            path = settings.pem_from_form(form, files, field, "key" if field == "key" else "cert", f"{prefix}-{field}")
            if path:
                setattr(s, field, path)
        if s.cert and s.tls == "prefer":
            # A client certificate needs TLS; prefer with one is on, as both layers read it.
            s.tls = "on"
        settings.check_pair(s.cert, s.key, s.key_password)
        s.connect_timeout = seconds_field(form, "connect_timeout", s.connect_timeout)
        s.lock_timeout = seconds_field(form, "lock_timeout", s.lock_timeout)
        s.statement_timeout = seconds_field(form, "statement_timeout", s.statement_timeout)
    return s, password, key_password


def default_sqlite():
    """This install's own SQLite file (data/state/dmtq.db3): where a move back to SQLite puts the data."""
    return os.environ.get("OPENDMTQ_DB") or core.DB


def changed_settings(form, files):
    """The server's own database reached another way (the Change form, or PUT /server/database's body): its settings with
    the form's encryption, authority, client certificate and key (an empty path takes one away), the key's password, the
    password (empty: the one set now stays), the time limits and the game server's connections. Returns (settings,
    password or None, key password or None, persistent or None)."""
    s = settings.database_settings().copy()
    if s.dialect == "sqlite":
        raise Refused(409, "sqlite", t("db.why_another"))
    tls = str(form.get("tls") or "").strip()
    if tls:
        if tls not in TLS_WORDS:
            raise Refused(400, "bad_field", t("db.why_url", detail=f"tls: {tls}"))
        s.tls = tls
    for field in ("ca", "cert", "key"):
        # The form shows each path it has now; an upload replaces it, an empty field takes it away.
        if (field + "_path") in form or (files and files.get(field + "_file")):
            path = settings.pem_from_form(form, files, field, "key" if field == "key" else "cert", f"database-{field}")
            setattr(s, field, path)
    password = form.get("password") or None
    key_password = form.get("key_password") or None
    if key_password is not None:
        s.key_password = key_password
    if password is not None:
        s.password = password
    if s.cert and s.tls == "prefer":
        s.tls = "on"
    if s.cert and s.tls == "off":
        raise Refused(400, "bad_pem", t("set.pem_pair"))
    settings.check_pair(s.cert, s.key, s.key_password)
    s.connect_timeout = seconds_field(form, "connect_timeout", s.connect_timeout)
    s.lock_timeout = seconds_field(form, "lock_timeout", s.lock_timeout)
    s.statement_timeout = seconds_field(form, "statement_timeout", s.statement_timeout)
    persistent = str(form.get("persistent") or "").strip() or None
    if persistent not in (None, "yes", "no"):
        raise Refused(400, "bad_field", t("db.why_url", detail=f"persistent: {persistent}"))
    if persistent is not None:
        s.persistent = persistent == "yes"
    return s, password, key_password, persistent


# ------------------------------------------------------------------------------------------------ a test

def test(target=None, move=False):
    """The group's Test: the server's own database (target None) answers, or the one target names answers and could take
    this server's data (data.move.check_target: its version, its rights, what it holds). move: the check of a move, which
    refuses the database the server keeps its data in already (it is no other: a move there would copy the data onto
    itself), as the move itself does. {"ok", "why", "detail", "ms", "dialect", "version", "size", "has_data", "words"}
    with the words the page says."""
    if target is not None and move:
        try:
            own = settings.database_settings()
        except data_settings.SettingsError:
            own = None
        if own is not None and same_database(own, target):
            look_ = described(target)
            return {"ok": False, "why": "same", "detail": "", "ms": None, "dialect": target.dialect, "version": "",
                    "size": None, "has_data": False, "own": True,
                    "words": t("db.test_failed", why=why_words("same", "", where_of(look_)))}
    if target is None:
        own = look()
        ok = own["state"] in ("ok", "read_only", "preparing")
        size = core.human(own["size"]) if own.get("size") is not None else ""
        words = (t("db.tested", ms=own.get("ms") or 0, kind=KINDS.get(own.get("dialect"), ""),
                   version=version_words(own.get("version", "")), size=size)
                 if ok else t("db.test_failed", why=why_words(own.get("why"), own.get("detail", ""), where_of(own))))
        return {"ok": ok, "why": own.get("why"), "detail": own.get("detail", ""), "ms": own.get("ms"),
                "dialect": own.get("dialect"), "version": own.get("version", ""), "size": own.get("size"),
                "has_data": None, "words": words}
    # The database the server runs on now (a change of its settings): its worker's lease there is this server's own.
    try:
        current = settings.database_settings()
    except data_settings.SettingsError:
        current = None
    out = data_move.check_target(target.for_tool(), own_id=own_id(),
                                 here=current is not None and same_database(current, target),
                                 own_address=core.PUBLIC_HOST or None,
                                 # The same database by another name: what a change of its settings names, and no move's.
                                 own=current.for_tool() if current is not None else None, change=not move)
    look_ = dict(described(target), **out)
    size = None
    if out.get("ok") and target.dialect == "sqlite":
        # The file with its log and the log's shared memory, as the server's own size is told.
        size = dbm.file_size(target.path) if os.path.isfile(target.path) else None
    elif out.get("ok"):
        try:
            db = dbm.Database.connect(target.for_tool(), "move", timed=False)
            try:
                size = db.size()
            finally:
                db.close()
        except dbm.DbError:
            size = None
    out["size"] = size
    if out.get("ok"):
        # Another database's own size says nothing of what it holds (an empty PostgreSQL database is some megabytes of its
        # own catalogue, an empty MySQL one 0 B): one that holds no data is said to be empty; one with data, another
        # server's or this server's own (the database it runs on, an earlier copy), its size.
        held = out.get("has_data") or out.get("own")
        out["words"] = t("db.tested", ms=out.get("ms") or 0, kind=KINDS.get(out.get("dialect"), ""),
                         version=version_words(out.get("version", "")),
                         size=core.human(size or 0) if held else t("db.size_empty"))
    else:
        out["words"] = t("db.test_failed", why=why_words(out.get("why"), out.get("detail", ""), where_of(look_)))
    return out


# ------------------------------------------------------------------------------------------------ the same database, another way

def keep_password_file(base, words, name):
    """A password kept for the server's next start in data/secrets, in a file of its own (base-<its digest's first
    twelve hex digits>), and how .env names it (settings.env_path). The running server reads the file .env named at its
    start (each new connection reads it again) until the restart a move or a change asks for: a new password never
    takes that file's place, which would send the old database the new one's password meanwhile. Files of this kind
    that neither names (an older change's) go. name: the variable that names it (DATABASE_PASSWORD_FILE)."""
    import hashlib
    kept = f"{base}-{hashlib.sha256(words.encode('utf-8')).hexdigest()[:12]}"
    path = settings.keep_secret(kept, (words + "\n").encode())
    folder = os.path.dirname(path)
    # The one the running server reads, as its start named it (a relative one from the install's folder).
    running = data_settings.install_file(os.environ.get(name, ""), os.environ)
    for other in os.listdir(folder):
        if other in (kept,) or not (other == base or other.startswith(base + "-")) or other.endswith(".tmp"):
            continue
        if running and os.path.abspath(os.path.join(folder, other)) == os.path.abspath(running):
            continue
        try:
            os.remove(os.path.join(folder, other))
        except OSError:
            pass
    return settings.env_path(path)


def write_env(target, password, key_password, persistent=None, keep_password=False):
    """.env for the server to reach target from its next start: DATABASE_URL (empty for this install's own SQLite file,
    as before 0.12.0), the password and the key's password each in a file of data/secrets (.env never holds them) named
    by DATABASE_PASSWORD_FILE and DATABASE_KEY_PASSWORD_FILE, and the variables that would beat those emptied. keep_password:
    the password's own setting left as it is (a change that typed none)."""
    updates = {"DATABASE_URL": "" if (target.dialect == "sqlite" and os.path.abspath(target.path) ==
                                      os.path.abspath(default_sqlite())) else url_of(target)}
    if target.dialect == "sqlite":
        updates.update({"DATABASE_PASSWORD": "", "DATABASE_PASSWORD_FILE": "", "DATABASE_KEY_PASSWORD": "",
                        "DATABASE_KEY_PASSWORD_FILE": ""})
    else:
        if password:
            # In a file of its own, named from the install's folder: data/ and .env taken elsewhere keep it.
            updates["DATABASE_PASSWORD_FILE"] = keep_password_file("database-password", password, "DATABASE_PASSWORD_FILE")
            updates["DATABASE_PASSWORD"] = ""
        elif not keep_password:
            updates.update({"DATABASE_PASSWORD_FILE": "", "DATABASE_PASSWORD": ""})
        elif target.password_from == "url":
            # The password was in the address and nothing else names one: it stays there.
            updates["DATABASE_URL"] = url_of(target, password=target.password)
        if key_password:
            updates["DATABASE_KEY_PASSWORD_FILE"] = keep_password_file("database-key-password", key_password,
                                                                       "DATABASE_KEY_PASSWORD_FILE")
            updates["DATABASE_KEY_PASSWORD"] = ""
        elif not target.cert:
            updates.update({"DATABASE_KEY_PASSWORD_FILE": "", "DATABASE_KEY_PASSWORD": ""})
    if persistent is not None:
        updates["DATABASE_PERSISTENT"] = persistent
    setup.save_env(updates)


def refuse_unless_here():
    """Refused (409 by_command, with the command) where these pages do not keep the database's settings: Docker Compose,
    Kubernetes, a host install started without its program, or a setting the environment fixes."""
    v = view()
    if not v["here"]:
        raise Refused(409, "by_command", v["by_words"] + " " + " / ".join(v["commands"]),
                      message="These pages do not change the database on this install: " + " / ".join(v["commands"]))


def apply_change(form, files):
    """The Change form's Apply (PUT /server/database): the same database reached another way, tested first, then in
    .env, and the server started again. Refused: an install where the command line does it, settings with which the
    database does not answer (nothing changed), another database (that is a move). Returns the words of what it did."""
    refuse_unless_here()
    s, password, key_password, persistent = changed_settings(form, files)
    own = settings.database_settings()
    out = test(s)
    if not out.get("ok"):
        raise Refused(409, "db_unreachable", t("db.not_applied", why=why_words(out.get("why"), out.get("detail", ""),
                                                                               where_of(described(s)))))
    # The same database: by its settings' names, or by another name for it (here).
    if not (same_database(own, s) or out.get("here")):
        raise Refused(409, "another", t("db.why_another"))
    write_env(s, password, key_password, persistent, keep_password=password is None)
    changed("server_settings:database", shown(s))
    words = t("db.applied", target=named(s))
    restart_soon()
    return words


def restart_soon(after=None):
    """The server's restart asked for a moment from now (RESTART_AFTER, read at the call), so that the page that asked
    sees its answer first (the Server page's Restart, lifecycle.restart_server)."""
    after = RESTART_AFTER if after is None else after

    def ask():
        try:
            lifecycle.request_file("restart.request", str(int(time.time())))
        except Refused:
            core.app.logger.warning("the restart after a change of the database could not be asked for")
    timer = threading.Timer(after, ask)
    # Never what keeps this process from ending (a test's, or a service stopping meanwhile).
    timer.daemon = True
    timer.start()
    changed("server:restart", "settings")


# ------------------------------------------------------------------------------------------------ a move

# php and setup-db.php as this install has them (migrations.py).
setup_db_command = core.setup_db_command


def prepare(target, password, key_password):
    """The target brought to this release's schema by the migrations' runner (setup-db.php --migrate-only), with its
    settings and nothing of the server's own. Returns None, or why it could not be."""
    command = setup_db_command()
    if command is None:
        return "no_php", ""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABASE_")}
    if target.dialect == "sqlite":
        args = command + [target.path, "--migrate-only"]
    else:
        args = command + ["--migrate-only"]
        # The password in the environment of the child alone, never on its command line.
        env["DATABASE_URL"] = url_of(target)
        if password:
            env["DATABASE_PASSWORD"] = password
        if key_password:
            env["DATABASE_KEY_PASSWORD"] = key_password
    try:
        p = subprocess.run(args, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "prepare", str(e)
    if p.returncode != 0:
        said = [line for line in (p.stderr + p.stdout).splitlines() if line.strip()]
        return "prepare", (said[-1].removeprefix("opendmtq: ") if said else f"exit {p.returncode}")[:300]
    return None


def copy_rounds(source, target, say, folder, hold=None, held=None):
    """A move's copy on a server that runs: the source's snapshot (one consistent read) loaded
    into the target, the target held to the snapshot (their dumps the same bytes); then the source's writes held (hold),
    and the tables whose rows changed since the snapshot (a game left open signing in, going on air, a write through the
    API) copied again, those alone, with the writes still held: nothing changes the source meanwhile, so such a round
    makes the two the same (before, each round let the writes go and copied every table again, and a server written to
    every few seconds never got there). hold: called once the first copy is in (hold_writes); what it returns (the way to
    let the writes go) goes into held, a list the caller reads whatever happens. Returns (rows by table, None) or (None,
    (why, table)): why "differ" (the target is not the snapshot it was given), "changing" (rows changed even under the
    hold: something writes past it)."""
    late = None
    counts = {}
    for round_ in range(COPY_ROUNDS):
        if late is not None and not late:
            return counts, None
        path = os.path.join(folder, f"snapshot-{round_}.db3")
        # The first round every table; then the ones that changed alone.
        data_move.snapshot(source, path, whole=True, tables=late)
        snap = dbm.Database.connect(data_settings.parse("sqlite:" + path), "move", timed=False)
        try:
            if round_ == 0:
                total = sum(int(snap.value(f"SELECT COUNT(*) FROM {t_.name}") or 0)
                            for t_ in data_move.copied_tables(data_move.schema_of(snap), whole=True)
                            if snap.table_exists(t_.name))
                say(tp("db.step_copy", n=f"{total:,}"))
            else:
                say(tp("db.step_again"))
            # Under the hold, a transaction of the target's own: nothing else writes there, and on one PostgreSQL
            # database with two schemas its guard is the one the hold keeps.
            counts.update(data_move.load(target, path, whole=True, tables=late, guarded=not held))
            if round_ == 0:
                say(tp("db.step_compare"))
            try:
                data_move.compare(snap, target, tables=late)
            except data_move.MoveError as e:
                return None, ("differ", e.table)
            if hold is not None and held is not None and not held:
                # From here on nothing else writes to the source: what it holds now is what the server has when it
                # starts again on the target.
                held.append(hold())
            # What the source wrote since this snapshot (the maintenance notice keeps songs from starting, not a game left
            # open from signing in): those tables copied again in the next round, under the hold.
            ours, _ = data_move.digests(source, late)
            theirs, _ = data_move.digests(snap, late)
            # The dump's own first line ("") names no table: a schema that changed meanwhile stops the move below.
            late = sorted(name for name in set(ours) | set(theirs) if name and ours.get(name) != theirs.get(name))
            if ours.get("") != theirs.get(""):
                return None, ("differ", "-")
        finally:
            snap.close()
            for suffix in ("", "-wal", "-shm", "-journal"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)
    if not late:
        return counts, None
    return None, ("changing", late[0])


def leave_restore_lease(s):
    """The restore's lease this process holds during a move given back on the database it leaves, once its writes are held
    (this process renews it no more): the restart ends this process before it could, and another server started on that
    database would find a restore running for up to a minute. Not on SQLite's file, whose one write lock the hold keeps
    (a move back to it clears its leases). One that cannot be given back runs out by itself."""
    if s.dialect == "sqlite":
        return
    try:
        with contextlib.closing(dbm.Database.connect(s.for_tool(), "move", timed=False)) as con:
            # Past the guard the hold keeps (execute() would wait for it): no copy carries a lease.
            con._run("DELETE FROM Lease WHERE name = ? AND holder = ?", ("restore", shared.HOLDER), False)
    except dbm.DbError as e:
        core.app.logger.info("the move's lease is left to run out: %s", e)


def hold_writes(s, limit=None):
    """Every write to the database s names held back from now until this process ends (the restart a move asks for),
    limit seconds pass (HOLD_LIMIT: a restart that never comes), or the function it returns is called (a move that
    stopped): a connection of its own takes the data layer's write guard alone (SQLite's write lock, the global guard on
    the others) and keeps it, so that every other writer (the game server, the players' site) waits at its own guard and
    is refused past its wait; and this process's own writes there are refused at once (data.db.hold_back), so that its
    pages and jobs say so rather than wait. Nothing written after a move's last copy is lost then: it is refused. Raises
    DbError where the guard cannot be taken (writers that held it past every try)."""
    limit = HOLD_LIMIT if limit is None else limit
    holder = dbm.Database.connect(s.for_tool(), "move", timed=False)
    # The holder itself writes nothing; it is the one connection the hold does not refuse.
    holder.holds = True
    for attempt in range(1, HOLD_TRIES + 1):
        try:
            holder._begin("restore")
            break
        except dbm.DbError as e:
            holder._rollback()
            # A writer that held the guard past this try's wait: another try, as a write transaction would.
            if attempt == HOLD_TRIES or e.kind not in ("busy", "lock_wait", "deadlock", "serialization"):
                holder.close()
                raise
    dbm.hold_back(s)
    leave_restore_lease(s)
    gone = threading.Event()

    def keep():
        # Held until the restart ends this process, or let go (a move that stopped, or a restart that never came).
        gone.wait(limit)
        dbm.let_go(s)
        holder._rollback()
        holder.close()

    keeper = threading.Thread(target=keep, name="move-hold", daemon=True)
    keeper.start()

    def let_go():
        # Let go at once and wholly: what comes next (the maintenance notice ended after a move that stopped) writes.
        gone.set()
        keeper.join(10)

    return let_go


logs.CHANGE_WORDS["server_settings:database-use"] = "db.change_use"


def own_id():
    """This server's database id (data.move.database_id: ServerState db_id), None where it cannot be read: a database
    with the same id holds a copy of this server's own data."""
    try:
        with settings.Opened() as db:
            return data_move.database_id(db)
    except (dbm.DbError, data_settings.SettingsError):
        return None


def own_holdings():
    """What this server's database holds of its own (data.move.holdings: players, plays, accounts, webhooks), None where it
    cannot be read."""
    try:
        with settings.Opened() as db:
            return data_move.holdings(db)
    except (dbm.DbError, data_settings.SettingsError):
        return None


def nothing_of_its_own(found=None):
    """True for a server with nothing of its own yet (no player, play, site account or webhook): a new one, which may take
    a database that holds another server's data as it is (use the data there) instead of copying its own over it."""
    found = own_holdings() if found is None else found
    return found is not None and not data_move.holds_data(found)


def stop_words(e, where=None):
    """Why a move stopped, in the page's words for what went wrong: never the system's or a driver's own text, which goes
    to the log (the caller logs the error whole). where: what a connection's reason names (where_of() of the target)."""
    if isinstance(e, OSError):
        if e.errno == errno.ENOSPC:
            return t("err.disk_full")
        # A file or a folder the move needs on this PC (the snapshot beside the backups, .env, a file kept aside).
        return t("db.why_file", path=e.filename or core.BACKUPS)
    if isinstance(e, data_move.MoveError):
        if e.why == "differ":
            return t("db.why_differ", table=e.table or "-")
        if e.why in ("older", "newer"):
            return t("db.why_source", why=t("db.state_preparing") if e.why == "older" else
                     t("db.state_newer", v=e.detail))
        return t("err.see_log")
    if isinstance(e, dbm.DbError):
        if e.why:
            # A connection's reason (either database's): the words the Test says it with.
            return why_words(e.why, "", where or {})
        if e.kind in ("busy", "lock_wait", "deadlock", "serialization", "moved"):
            return t("err.db_busy")
        if e.kind == "read_only":
            return t("db.why_read_only")
    return t("err.see_log")


def backup_target(target, folder):
    """The data another server keeps in target, in a backup of this server's Backups page before a move replaces it
    (opendmtq-server-backup-<time>-before-replace.tar.gz: its database's snapshot alone, at its schema's version, which
    the page restores as any backup). Returns the archive's name."""
    from . import backups
    os.makedirs(core.BACKUPS, exist_ok=True)
    # Named as another server's data (server_data.OTHER_SERVER): its own kind on the Backups page, never this server's
    # newest backup.
    path = backups.new_backup_path("before-replace")
    snap = os.path.join(folder, "replaced.db3")
    db = dbm.Database.connect(target.for_tool(), "move", timed=False)
    try:
        data_move.snapshot(db, snap)
    finally:
        db.close()
    # Under another name until it is whole: a stop must not leave half an archive on the list with a Restore button.
    partial = path + ".part"
    try:
        with backups.private_file(partial) as out, tarfile.open(fileobj=out, mode="w:gz") as tar:
            tar.add(snap, arcname="dmtq.db3")
    except (OSError, tarfile.TarError):
        if os.path.exists(partial):
            os.remove(partial)
        raise
    os.replace(partial, path)
    return os.path.basename(path)


def yes(value):
    """A form's or the API's yes (yes, true, 1, on)."""
    return str(value or "").strip().lower() in ("yes", "true", "1", "on")


# What a move under way goes through, as its log names each stage (db.step_*), for its sheet: maintenance only where
# players could start a song, the backup only before a replace; taking another server's data as it is, no copy.
STAGES_MOVE = ("db.step_test", "db.step_check", "db.step_quiet", "db.step_prepare", "db.step_backup", "db.step_copy",
               "db.step_compare", "db.step_switch")
STAGES_USE = ("db.step_test", "db.step_prepare", "db.step_use")


def stages_of(use, quiet, replace):
    """The stages a move goes through (STAGES_MOVE, STAGES_USE), those it skips left out."""
    if use:
        return list(STAGES_USE)
    return [key for key in STAGES_MOVE if (key != "db.step_quiet" or quiet) and (key != "db.step_backup" or replace)]


@core.app.template_global()
def move_stages(job_id):
    """The stages of the move job_id runs, for its sheet (settings_macros.html moving_page): the ones its job said it goes
    through, else every stage of a move."""
    from . import jobs
    job = jobs._jobs.get(job_id) if job_id else None
    stages = job.get("stages") if job else None
    return list(stages) if isinstance(stages, (list, tuple)) and stages else stages_of(False, True, False)


def start_move(form, files):
    """The Move form's Move (POST /server/database/move): the target tested at once (an answer the page can say before
    any job), then the move as a job: this server's data checked, the maintenance notice on where it has
    players, the target prepared, every table copied and compared, the move's record left in the new database, .env, and
    the restart. Another server's data there (the form's replace, or its "there" choice): kept in a backup of the Backups
    page, then replaced; or, on a server with nothing of its own yet (use_data, "there" = use), taken as it is: the target
    prepared and the server started on it, nothing copied. A copy of this server's own data there (an earlier move) is
    replaced without asking. A database another running server works on is refused. From the last copy to the restart,
    the source takes no write (hold_writes). The source is never written; whatever stops the move leaves the server on
    it. Returns the job's id."""
    refuse_unless_here()
    target, password, key_password = target_from_form(form, files, prefix="target")
    source = settings.database_settings()
    src = look(source)
    if src["state"] not in ("ok", "read_only"):
        raise Refused(409, "db_source", t("db.move_failed", why=t("db.why_source", why=state_words(src)[0]),
                                          source=named(source)))
    if same_database(source, target):
        raise Refused(409, "same_database", t("db.move_failed", why=t("db.why_same"), source=named(source)))
    checked = test(target, move=True)
    if not checked.get("ok"):
        raise Refused(409, API_CODES.get(checked.get("why"), "db_unreachable"),
                      t("db.move_failed", why=why_words(checked.get("why"), checked.get("detail", ""),
                                                        where_of(dict(described(target), **checked))),
                        source=named(source)))
    network = target.dialect != "sqlite"
    # Another server's data there (has_data: a copy of this server's own, from an earlier move, is no one else's).
    other = bool(checked.get("has_data")) and network
    # What becomes of another server's data there: used as it is (the page's choice "use", the API's use_data) or
    # replaced (the page's "replace" or its box, the API's replace); nothing there, a move as any other.
    there = str(form.get("there") or "").strip()
    use = other and (there == "use" or yes(form.get("use_data")))
    replace = other and (there == "replace" or yes(form.get("replace")))
    fresh = nothing_of_its_own() if other else False
    if use and not fresh:
        # Taking another server's data as it is: only a server with nothing of its own (its own would be left behind).
        raise Refused(409, "db_not_used", t("db.move_failed", why=t("db.why_use_own"), source=named(source)))
    if other and not (use or replace):
        raise Refused(409, "db_not_empty", t("db.move_there_fresh") if fresh else t("db.move_replace"))
    # A "MySQL or MariaDB" server named by what it said it is: .env and the words then say mariadb:// for a MariaDB, and its
    # starts need not ask again.
    if target.dialect in ("mysql", "mariadb") and checked.get("dialect") in ("mysql", "mariadb"):
        target.dialect = checked["dialect"]
    # The answer of the test, and what the page said of it, before the job starts its log.
    tested = core.plain(checked["words"])
    # Maintenance only where a player could start a song meanwhile (a new server has none).
    quiet = bool(src.get("players")) and not use
    backup_first = replace
    stages = stages_of(use, quiet, backup_first)

    def work(say):
        said = []
        say(tp("db.step_test"))
        say(tested)
        from . import song_pages
        was_on = bool(song_pages.songs.maintenance()[0])
        quieted = False
        # The way to let the source's writes go again (hold_writes), once they are held.
        held = []
        folder = tempfile.mkdtemp(prefix=".moving-", dir=core.BACKUPS if os.path.isdir(core.BACKUPS) else None)

        def stopped(why):
            # The way back: the source's writes let go, the maintenance notice as it was, the server on its own
            # database, and why.
            for let_go in held:
                let_go()
            if quieted and not was_on:
                try:
                    song_pages.set_notice(False, "")
                except Exception:  # noqa: BLE001 - the move's words come first; the notice is the owner's to end then
                    core.app.logger.exception("the maintenance notice could not be ended after a move stopped")
            return [("bad", t("db.move_failed", why=why, source=named(source)))], False

        def switch(record, kind):
            # The move's record and its line in the record of changes, in the new database (the source is never
            # written, and the server reads the new one from its restart on), then .env and the restart.
            dst_db = dbm.Database.connect(target.for_tool(), "move", timed=False)
            try:
                dst_db.execute("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, ?) ON CONFLICT (name) "
                               "DO UPDATE SET value = excluded.value, changed_at = excluded.changed_at",
                               (MOVE_ROW, json.dumps(record), record["at"]))
                try:
                    # Whoever sent the form or the API's call, as the job acts for them (core.acting_as).
                    insights.audit_note(dst_db, kind, f"{shown(source)} > {shown(target)}",
                                        who=getattr(core._acting, "who", None) or "")
                except dbm.DbError as e:
                    # The record of changes never stands in the move's way (core.note_change's rule).
                    core.app.logger.warning("the record of changes could not take the move: %s", e)
            finally:
                dst_db.close()
            write_env(target, password, key_password)
            restart_soon()

        try:
            if use:
                # Another server's data, taken as it is on a server with nothing of its own: the target brought to this
                # release's schema (an older one upgrades as every start does), then the switch; nothing is copied.
                say(tp("db.step_prepare"))
                failed = prepare(target, password, key_password)
                if failed:
                    why, detail = failed
                    core.app.logger.warning("a move: the new database could not be prepared: %s", detail)
                    return stopped(t("db.why_no_php") if why == "no_php" else t("db.why_prepare"))
                say(tp("db.step_use"))
                # Where the other server ran is no place of this one's: its address records go, so that this server's
                # first start there notes no move from that server's address (its site would tell players for a month
                # that this server moved, and to install its app over theirs).
                dst_db = dbm.Database.connect(target.for_tool(), "move", timed=False)
                try:
                    data_move.forget_place(dst_db)
                finally:
                    dst_db.close()
                # From here to the restart nothing written to the file the server leaves is lost: it is refused.
                held.append(hold_writes(source))
                holds = checked.get("holds") or {}
                switch({"from": shown(source), "to": shown(target), "from_d": place_of(source), "to_d": place_of(target),
                        "at": int(time.time()), "kind": "use",
                        "maintenance_was": was_on, "said": False, "ended": False, "players": holds.get("players", 0),
                        "plays": holds.get("plays", 0)}, "server_settings:database-use")
                # Its stage said it already (the log's last line): nothing more to say until the page it lands on.
                return said, True
            say(tp("db.step_check"))
            src_db = dbm.Database.connect(source.for_tool(), "move", timed=False)
            try:
                report = data_move.check_source(src_db, target.dialect)
            finally:
                src_db.close()
            for kind, key in (("too_long", "db.why_too_long"), ("bad_value", "db.why_bad_value")):
                if report.get(kind):
                    rows = report[kind]
                    tables = sorted({r[0] for r in rows})
                    listed = "; ".join(f"{r[0]} {r[2]}: {r[1]}" for r in rows[:10])
                    return stopped(t(key, n=len(rows), table=", ".join(tables), rows=listed))
            if quiet:
                say(tp("db.step_quiet"))
                if not was_on:
                    song_pages.set_notice(True, "")
                quieted = True
            say(tp("db.step_prepare"))
            if target.dialect == "sqlite" and os.path.exists(target.path):
                # A file there already is kept aside, never written over.
                os.replace(target.path, f"{target.path}.before-move-{time.strftime('%Y%m%d-%H%M%S')}")
            failed = prepare(target, password, key_password)
            if failed:
                why, detail = failed
                core.app.logger.warning("a move: the new database could not be prepared: %s", detail)
                return stopped(t("db.why_no_php") if why == "no_php" else t("db.why_prepare"))
            backup = None
            if backup_first:
                # The data another server keeps there, on this server's Backups page before anything of it goes: read
                # once it is at this release's schema (an older one upgraded as its own start would), as every backup.
                say(tp("db.step_backup"))
                backup = backup_target(target, folder)
            src_db = dbm.Database.connect(source.for_tool(), "move", timed=False)
            try:
                dst_db = dbm.Database.connect(target.for_tool(), "move", timed=False)
                try:
                    counts, failure = copy_rounds(src_db, dst_db, say, folder, hold=lambda: hold_writes(source), held=held)
                    if failure:
                        return stopped(t("db.why_changing" if failure[0] == "changing" else "db.why_differ",
                                         table=failure[1]))
                finally:
                    dst_db.close()
            finally:
                src_db.close()
            say(tp("db.step_switch"))
            # The move's record, for the start on the new database (the maintenance notice as it was before the move)
            # and the page it lands on (where the data is now, once).
            switch({"from": shown(source), "to": shown(target), "from_d": place_of(source), "to_d": place_of(target),
                    "at": int(time.time()), "kind": "move",
                    "maintenance_was": was_on, "quieted": quieted, "said": False, "ended": False,
                    "not_utf8": report.get("not_utf8", 0), "rows": sum(counts.values()) if counts else 0,
                    "backup": backup}, "server_settings:database-move")
            # The switch's stage said it already (the log's last line, once); what more there is to say follows it.
            if backup:
                said.append(("ok", t("db.replaced_kept", name=backup)))
            if report.get("not_utf8"):
                said.append(("ok", t("db.not_utf8", n=report["not_utf8"])))
            return said, True
        except (dbm.DbError, data_move.MoveError, OSError) as e:
            # The error itself in the log; the page says what went wrong in its own words.
            core.app.logger.exception("a move to another database stopped")
            return stopped(stop_words(e, where_of(described(target))))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    try:
        return lifecycle.beside_no_restore("db-move", work, target=shown(target), stages=stages)
    except Refused as e:
        if e.code == "busy":
            raise Refused(409, "move_running", t("db.move_failed", why=t("db.why_busy"), source=named(source))) from e
        raise


def move_record():
    """The record a move left in the server's database (MOVE_ROW), and its row's text as it was read: (None, None) for
    none, or a database that cannot be read."""
    try:
        with settings.Opened() as db:
            raw = db.value("SELECT value FROM ServerState WHERE name = ?", (MOVE_ROW,))
    except (dbm.DbError, data_settings.SettingsError):
        return None, None
    try:
        record = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return None, None
    return (record, raw) if isinstance(record, dict) else (None, None)


def mark_record(record, raw, **changes):
    """The move's record with changes, written only over the text read (raw): True for the one look that wrote it, so
    that whichever replica or look comes first does each thing once."""
    new = dict(record, **changes)
    try:
        with settings.Opened() as db:
            db.execute("UPDATE ServerState SET value = ? WHERE name = ? AND value = ?", (json.dumps(new), MOVE_ROW, raw))
            return db.changes() == 1
    except (dbm.DbError, data_settings.SettingsError):
        return False


def after_move():
    """At this service's start (core.at_start), on the database a move went to: the maintenance notice the move put on
    ended, unless it was on before the move, and the start on it in the record of changes; once, whatever looks at
    the pages (the server's game took no song's start until then). True once done, or with nothing to do; False while
    the database cannot be read (the next request tries again)."""
    record, raw = move_record()
    if raw is None:
        # No move, or the database away: away is tried again at the next request.
        try:
            with settings.Opened():
                return True
        except (dbm.DbError, data_settings.SettingsError):
            return False
    if record.get("ended", True):
        # Ended already, or a move's record from before this release (its page's look ends it, landing()).
        return True
    if not mark_record(record, raw, ended=True):
        return True
    if not record.get("maintenance_was"):
        from . import song_pages
        try:
            # Only a notice the move turned on (one on before it stays on: its owner's).
            if song_pages.songs.maintenance()[0]:
                song_pages.set_notice(False, "")
        except Exception:  # noqa: BLE001 - the game's notice ends at the next look of the Server page then
            core.app.logger.exception("the maintenance notice could not be ended after a move")
            return True
    core.note_change("server_settings:database-moved", str(record.get("to", "")), "", {})
    return True


core.at_start(after_move)


def landing():
    """After a move, on the first look at the Server page (or the setup's address step) from the new database: the
    maintenance notice ended where the start has not done it yet (a record from before this release), and the words of
    where the data is now, once. Returns those words, or []."""
    record, raw = move_record()
    if record is None or record.get("said"):
        return []
    ended = record.get("ended", False)
    # Said once, whichever replica or look comes first.
    if not mark_record(record, raw, said=True, ended=True):
        return []
    if not ended and not record.get("maintenance_was"):
        from . import song_pages
        try:
            if song_pages.songs.maintenance()[0]:
                song_pages.set_notice(False, "")
        except Exception:  # noqa: BLE001 - the words of the move come first
            core.app.logger.exception("the maintenance notice could not be ended after a move")
        changed("server_settings:database-moved", str(record.get("to", "")))
    # Each database as the sentences name it (a record from before these names: its address as it was kept).
    target, source = named(record.get("to_d") or record.get("to", "")), named(record.get("from_d") or record.get("from", ""))
    if record.get("kind") == "use":
        return [t("db.used", target=target, source=source,
                  players=players_words(record.get("players")), plays=plays_words(record.get("plays")))]
    said = [t("db.moved", target=target, source=source)]
    if record.get("backup"):
        said.append(t("db.replaced_kept", name=record["backup"]))
    if record.get("not_utf8"):
        said.append(t("db.not_utf8", n=record["not_utf8"]))
    return said


def migrate_job():
    """The migrations run on the server's own database as a job (POST /server/database/migrate): setup-db.php
    --migrate-only. Returns the job's id."""
    command = setup_db_command()
    if command is None:
        raise Refused(409, "no_php", t("db.why_no_php"))
    s = settings.database_settings()
    args = command + ([s.path, "--migrate-only"] if s.dialect == "sqlite" else ["--migrate-only"])
    return jobs.start_job("db-migrate", args)


# ------------------------------------------------------------------------------------------------ the API

def form_of(args):
    """The API's body as the page's form names its fields (an upload is the page's alone: the API gives paths)."""
    out = {}
    for key, value in args.items():
        if key in ("ca", "cert", "key"):
            out[key + "_path"] = value or ""
        elif value is not None:
            out[key] = str(value) if not isinstance(value, bool) else ("yes" if value else "no")
    return out


@api.handler
def server_database_get(args):
    """The server's database as the Database group shows it."""
    look_ = look()
    out = {k: look_.get(k) for k in ("dialect", "shown", "path", "host", "port", "name", "user", "tls", "ca", "cert",
                                     "key", "password_from", "key_password_from", "persistent", "timeouts", "state",
                                     "why", "version", "schema", "code_schema", "size", "plays", "players")}
    out["why_words"] = core.plain(why_words(look_.get("why"), look_.get("detail", ""), where_of(look_))) if look_.get("why") else None
    out["source"] = settings.outer_source("DATABASE_URL") or "default"
    out["may_change"] = view()["here"]
    return out


@api.handler
def server_database_test(args):
    """A test of the server's database, or of another."""
    if args.get("url"):
        target, _, _ = target_from_form(form_of(args), None, prefix="target")
        out = test(target)
    else:
        out = test(None)
    return {"ok": bool(out.get("ok")), "why": out.get("why"), "message": core.plain(out["words"]), "ms": out.get("ms"),
            "dialect": out.get("dialect"), "version": out.get("version", ""), "size": out.get("size"),
            "has_data": out.get("has_data")}


@api.handler
def server_database_put(args):
    """The same database reached another way."""
    words = apply_change(form_of(args), None)
    return {"message": core.plain(words), "restarting": True}, 202


@api.handler
def server_database_move(args):
    """A move to another database, as a job."""
    return api.started(start_move(form_of(args), None))


@api.handler
def server_database_migrate(args):
    """The migrations, as a job."""
    return api.started(migrate_job())


@api.handler
def server_database_dump(args):
    """The canonical dump of the server's database, as a download."""
    # A database behind or ahead of this release's schema, or one that does not answer, has no canonical dump.
    look_ = look()
    if look_.get("state") not in ("ok", "read_only"):
        raise Refused(409, "db_not_ready", state_words(look_)[0])
    # Written to a file beside the backups first (a database may be larger than memory), sent, and removed once sent.
    fd, path = tempfile.mkstemp(prefix=".opendmtq-dump-", suffix=".jsonl",
                                dir=core.BACKUPS if os.path.isdir(core.BACKUPS) else None)
    try:
        # UTF-8 with Unix line ends on every system: two dumps compare byte for byte wherever they were made.
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            with settings.Opened(settings.database_settings().for_tool()) as db:
                data_move.dump(db, out)
    except BaseException:
        os.remove(path)
        raise
    size = os.path.getsize(path)

    def chunks():
        # The file read out in pieces, and removed once sent (or once the caller went away: the generator is closed).
        try:
            with open(path, "rb") as f:
                while True:
                    piece = f.read(1 << 16)
                    if not piece:
                        return
                    yield piece
        finally:
            os.remove(path)

    name = f"opendmtq-dump-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    return core.app.response_class(chunks(), mimetype="application/x-ndjson", direct_passthrough=True,
                                   headers={"Content-Disposition": f'attachment; filename="{name}"',
                                            "Content-Length": str(size)})
