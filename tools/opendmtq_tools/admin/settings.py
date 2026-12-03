"""The Server page's Settings card: the server's settings in detail, one sheet of four groups (the database, the cache,
monitoring, HTTPS), each a heading with its lamp and state, rows of label, value and where the value comes from, and a
line of actions. This module holds what every group shares and the Monitoring group itself: the settings'
registry (server/schema/settings.json, which both data layers and the command line read), where each value comes from
(the process's environment, .env, the Helm chart's values, these pages, the default) and whether these pages may change
it, the behaviour settings these pages keep in the database (ServerState: name = the setting's key, value = its JSON
text, as metrics.py and ./opendmtq settings read and write them), the certificates' lines, and the files a form gives
(an upload or a path on the server PC). The Database group is database_card.py, the Cache group cache_card.py, the HTTPS
group https_card.py.

Each action is a function the page (lifecycle.py's forms) and the API (the handlers here, registered with api.handler:
api.py imports this module by its HANDLER_MODULES, and lifecycle.py binds it at the first request where that is not
there) both call, as on the other pages. Imported after api.py's table exists: lifecycle.py imports it only inside its
functions.
"""

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import ssl
import sys
import tempfile
import threading
import time

from markupsafe import Markup, escape
from ..data import db as dbm
from ..data import schema as data_schema
from ..data import settings as data_settings
from . import api, core, lifecycle, logs, setup
from .core import Refused, changed, t, tp

# What the record of changes (the Logs page's third tab) calls each change of the Settings card: added to its table here,
# with the card, so that its lines read in the page's words as every other change's.
logs.CHANGE_WORDS.update({
    "server_settings:set": "set.change_set", "server_settings:unset": "set.change_unset",
    "server_settings:database": "db.change_set", "server_settings:database-move": "db.change_move",
    "server_settings:database-moved": "db.change_moved", "server_settings:cache": "cache.change_set",
    "server_settings:cache-empty": "cache.change_empty",
})

# ------------------------------------------------------------------------------------------------ the registry

# The settings these pages keep in the database (read as the server runs, no restart), each with the words of its values.
BEHAVIOUR = ("METRICS", "METRICS_FROM", "LOG_FORMAT", "LOG_LEVEL")
CHOICE_WORDS = {
    "METRICS": {"on": "mon.on", "off": "mon.off"},
    "METRICS_FROM": {"local": "mon.from_local", "lan": "mon.from_lan", "token": "mon.from_token"},
    "LOG_FORMAT": {"text": "mon.format_text", "json": "mon.format_json"},
    "LOG_LEVEL": {"info": "mon.level_info", "debug": "mon.level_debug", "warning": "mon.level_warning"},
}
# The words of each place a value comes from, by its key, for a sentence that names it; and
# one short word each for the rows' last cell, quiet beside the value the eye reads.
SOURCE_WORDS = {"env_file": "set.source_env_file", "env": "set.source_env", "helm": "set.source_helm",
                "db": "set.source_db", "default": "set.source_default"}
SOURCE_SHORT = {"env_file": "set.src_env_file", "env": "set.src_env", "helm": "set.src_helm", "db": "set.src_db",
                "default": "set.src_default"}
# The behaviour settings as settings.json's rows have them, for a tools image without server/schema (the images copy it
# from 0.12.0 on): their kind, default, choices and what a change needs. The file's own rows come first where it is there.
BUILT_IN = [
    {"key": "METRICS", "kind": "behaviour", "default": "on", "choices": ["on", "off"], "change": "nothing"},
    {"key": "METRICS_FROM", "kind": "behaviour", "default": "lan", "choices": ["local", "lan", "token"], "change": "nothing"},
    {"key": "LOG_FORMAT", "kind": "behaviour", "default": "text", "choices": ["text", "json"], "change": "reload"},
    {"key": "LOG_LEVEL", "kind": "behaviour", "default": "info", "choices": ["info", "debug", "warning"], "change": "reload"},
]
# The registry read once, and again when its file changes (a host install's update brings a new one).
_registry = {"at": None, "settings": []}
_registry_lock = threading.Lock()


def registry_path():
    """server/schema/settings.json, beside the schema the data layers read (OPENDMTQ_APP/schema in the images, else the
    repository's)."""
    return os.path.join(data_schema.schema_folder(), "settings.json")


def registry():
    """Every server setting the registry names, as its rows: key, kind (connection or behaviour), default, choices,
    change (nothing, reload, restart), parts, words, secret, about; with the behaviour settings' built-in rows where its
    file is not there or lacks them (BUILT_IN)."""
    return file_registry() + [row for row in BUILT_IN if row["key"] not in {r.get("key") for r in file_registry()}]


def file_registry():
    """settings.json's rows, read again only when the file changed (the card asks on every look); [] without it."""
    path = registry_path()
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return []
    with _registry_lock:
        if _registry["at"] != (path, mtime):
            try:
                with open(path, encoding="utf-8") as f:
                    _registry["settings"] = list(json.load(f).get("settings", []))
                _registry["at"] = (path, mtime)
            except (OSError, ValueError):
                return []
        return list(_registry["settings"])


def entry(key):
    """The registry's row of a setting (its key in any letter case), or None for a name it does not have."""
    wanted = str(key or "").strip().upper()
    return next((s for s in registry() if s.get("key") == wanted), None)


# ------------------------------------------------------------------------------------------------ where values come from

def install_kind():
    """windows, host, docker or kubernetes, as the Server page says it (lifecycle.install_kind)."""
    return lifecycle.install_kind()


def pages_write_env():
    """True where these pages keep the connection settings themselves: a host install and the Windows bundle, whose .env
    they write (setup.save_env) and whose program starts every part again with it (the Server page's Restart)."""
    return bool(setup.HOST_INSTALL and setup.ENV_FILE and lifecycle.can_run_itself())


def env_file_values():
    """.env as these pages read it, where they can (a host install, the Windows bundle): name to value, the quotes around
    a value taken off; {} elsewhere."""
    if not (setup.HOST_INSTALL and setup.ENV_FILE):
        return {}
    out = {}
    try:
        # Notepad's byte order mark would join the first line's key.
        with open(setup.ENV_FILE, encoding="utf-8-sig") as f:
            for line in f.read().splitlines():
                key, sep, value = line.partition("=")
                key = key.strip().removeprefix("export ").strip()
                # A comment, or a line that sets nothing.
                if sep and key and not key.startswith("#"):
                    out[key] = value.strip().strip("'\"")
    except OSError:
        pass
    return out


def outer_source(key, file_values=None):
    """Where a setting comes from outside the database, or None: env_file (.env: a host install's, or Docker Compose's,
    which hands .env's values to the containers), env (the process's environment, set by whoever started it), helm (the
    chart's values, on Kubernetes). An empty value is no value, as both data layers read one."""
    kind = install_kind()
    in_env = (os.environ.get(key) or "").strip() != ""
    if kind == "kubernetes":
        return "helm" if in_env else None
    if kind == "docker":
        # Compose passes .env's line to the container (compose.yaml's environment: KEY: ${KEY:-}).
        return "env_file" if in_env else None
    values = env_file_values() if file_values is None else file_values
    # A host install's program hands .env to its parts in their environment: a key .env names is .env's, set or empty (an
    # empty line is no value, and this process's environment may still hold what .env had before these pages changed it,
    # until the restart); only a key .env does not name comes from whoever started the program.
    if key in values:
        return "env_file" if (values.get(key) or "").strip() != "" else None
    return "env" if in_env else None


def outer_value(key, file_values=None):
    """A setting's value from outside the database (outer_source's), or ''."""
    if outer_source(key, file_values) == "env_file" and install_kind() in ("host", "windows"):
        values = env_file_values() if file_values is None else file_values
        return (values.get(key) or "").strip()
    return (os.environ.get(key) or "").strip()


def source_words(source):
    """The words of where a value comes from: the place alone (.env, the environment), for a line that names it."""
    return t(SOURCE_WORDS.get(source, "set.source_default"))


def source_cell(source):
    """A row's cell of where its value comes from, one short word: .env, Environment, Helm, These pages, Default."""
    return t(SOURCE_SHORT.get(source or "default", "set.src_default"))


# ------------------------------------------------------------------------------------------------ the database

def database_settings():
    """The server's database as these pages reach it: DATABASE_URL and the rest from this process's environment, else the
    SQLite file these pages were given (OPENDMTQ_DB), as core.database_settings() reads it where it has one."""
    found = getattr(core, "database_settings", None)
    if found is not None:
        return found()
    env = {name: os.environ[name] for name in data_settings.NAMES if name in os.environ}
    # The file these pages were given (their tests' own too): it counts only where DATABASE_URL names no other database.
    env["OPENDMTQ_DB"] = core.DB
    return data_settings.parse_env(env)


class Opened:
    """A connection of the data layer for a with block, closed at its end (these pages ask a few things of the database a
    look: no pool of their own)."""

    def __init__(self, settings=None, role="admin"):
        self.settings, self.role, self.db = settings, role, None

    def __enter__(self):
        if self.settings is None and self.role == "admin" and database_settings().dialect != "sqlite":
            # The server's own database: one that does not answer is waited for once by a page (Pool.connect).
            self.db = core.pool().connect()
        else:
            self.db = dbm.Database.connect(self.settings or database_settings(), self.role)
        return self.db

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.close()
        return False


def kept_values(names):
    """The behaviour settings the database keeps (ServerState rows: name = the key, value = its JSON text): {name: value}
    of those it has. {} while the database cannot be asked or is not prepared (no ServerState yet)."""
    out = {}
    try:
        with Opened() as db:
            for name in names:
                try:
                    raw = db.value("SELECT value FROM ServerState WHERE name = ?", (name,))
                except dbm.DbError:
                    return out
                try:
                    value = json.loads(raw) if isinstance(raw, str) else None
                except ValueError:
                    value = None
                # Only a text is a setting's value; anything else there counts as nothing kept.
                if isinstance(value, str) and value:
                    out[name] = value.lower()
    except (dbm.DbError, data_settings.SettingsError):
        pass
    return out


def keep(name, value):
    """A behaviour setting kept in the database (value None: its row deleted, back to the default), as ./opendmtq settings
    set and unset keep it. Raises Refused (500, not_kept) when the database cannot keep it."""
    try:
        with Opened() as db:
            if value is None:
                db.execute("DELETE FROM ServerState WHERE name = ?", (name,))
            else:
                # One row a setting, whole, with the moment it changed.
                db.execute("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, ?) ON CONFLICT (name) DO "
                           "UPDATE SET value = excluded.value, changed_at = excluded.changed_at",
                           (name, json.dumps(value), int(time.time())))
    except (dbm.DbError, data_settings.SettingsError) as e:
        raise Refused(500, "not_kept", t("mon.not_kept", why=str(e)[:200])) from e


# ------------------------------------------------------------------------------------------------ every setting

def value_of(key, kept=None, file_values=None):
    """A setting's value and where it comes from: (value, source), source one of SOURCE_WORDS' keys. A behaviour setting
    the outside does not set comes from the database when these pages keep it there."""
    found = entry(key) or {"key": key, "kind": "behaviour" if key in BEHAVIOUR else "connection", "default": ""}
    outer = outer_source(key, file_values)
    if outer:
        return outer_value(key, file_values).lower() if key in BEHAVIOUR else outer_value(key, file_values), outer
    if found.get("kind") == "behaviour":
        kept = kept_values([key]) if kept is None else kept
        if key in kept:
            return kept[key], "db"
    return str(found.get("default") or ""), "default"


def may_change(key, source):
    """True where these pages may change a setting: a behaviour setting nobody sets outside the database, on every
    install; a connection setting on an install whose .env these pages keep, unless the process's own environment sets
    it (which .env does not change)."""
    found = entry(key) or {}
    if found.get("kind") == "behaviour" or key in BEHAVIOUR:
        return source in ("db", "default")
    return pages_write_env() and source in ("env_file", "default")


def listing():
    """Every setting as the API's GET /settings gives it: key, kind, value (a secret's as set or not: never itself),
    source, default, choices, change (what a change needs), parts, may_change."""
    file_values = env_file_values()
    kept = kept_values(BEHAVIOUR)
    out = []
    for s in registry():
        key = s["key"]
        value, source = value_of(key, kept, file_values)
        if s.get("secret"):
            # Set or not, never itself.
            value = "set" if value else ""
        elif key in ("DATABASE_URL", "CACHE_URL") and value:
            # The address, never a password in it.
            value = re.sub(r"(://[^:@/]*):[^@]*@", r"\1@", value)
        out.append({"key": key, "kind": s.get("kind"), "value": value, "source": source, "default": s.get("default", ""),
                    "choices": s.get("choices"), "change": s.get("change"), "parts": s.get("parts", []),
                    "may_change": may_change(key, source)})
    return out


# The routes and commands that change each connection setting (a PUT /settings of one says where to go instead).
CONNECTION_ROUTES = {"DATABASE": ("PUT /server/database, POST /server/database/move", "db set, db move"),
                     "CACHE": ("PUT /server/cache, DELETE /server/cache", "cache use, cache off"),
                     "PUBLIC_HOST": ("POST /server/port", "port"), "LISTEN_PORT": ("POST /server/port", "port"),
                     "SERVER_NAME": ("POST /server/name", "name"), "ADMIN_PASSWORD": ("POST /server/password", "password")}


def change_setting(name, value):
    """A behaviour setting kept by these pages (value None: back to its default), for the Monitoring group's Save and the
    API alike. Refused: a name the registry does not have (404), a connection setting (409 connection: its own route),
    one the environment, .env or the chart sets (409 setting_fixed, with its source), a value it does not take (400).
    Returns (changed: bool, the value now)."""
    found = entry(name)
    if found is None:
        raise Refused(404, "no_setting", message=f"No setting is called {name}: GET /settings lists them.")
    key = found["key"]
    if found.get("kind") != "behaviour":
        route = next((r for k, r in CONNECTION_ROUTES.items() if key == k or key.startswith(k + "_")), None)
        raise Refused(409, "connection", message=f"{key} is a connection setting" +
                      (f": {route[0]} changes it (./opendmtq {route[1]})." if route else "."))
    now, source = value_of(key)
    if not may_change(key, source):
        raise Refused(409, "setting_fixed", t("mon.fixed", where=source_words(source)),
                      message=f"{key} is set in {tp(SOURCE_WORDS[source])}, which counts over these pages.", source=source)
    if value is not None:
        value = str(value).strip().lower()
        if found.get("choices") and value not in found["choices"]:
            raise Refused(400, "bad_value", t("mon.bad_value", name=key, choices=", ".join(found["choices"])))
    after = value if value is not None else str(found.get("default") or "")
    if value is None and source == "default":
        # Nothing kept, nothing to take out.
        return False, after
    if value is not None and value == now and source == "db":
        return False, after
    keep(key, value)
    changed("server_settings:" + ("unset" if value is None else "set"), f"{key}={after}")
    return after != now, after


# ------------------------------------------------------------------------------------------------ the Monitoring group

def metrics_address():
    """Where other programs read the figures: the server's own address, as the phones call it."""
    return f"http://{core.PUBLIC_HOST}/opendmtq/metrics"


def address_words(url):
    """An address as the pages show it in running text, a line break allowed after each slash of its path (<wbr>) and
    nowhere inside a word: on a phone the Monitoring tile split "metr|ics" when the address did not fit its line whole."""
    # After a slash of the path: not between the scheme's two, nor right after them (the host stays with its scheme).
    return Markup("<wbr>").join(escape(part) for part in re.split(r"(?<=/)(?<!://)(?!/)", url) if part)


def scrape_example(who):
    """A scrape for Prometheus' configuration at this server's address (mon.scrape), with the token's file where only a
    token reads the figures."""
    lines = ["- job_name: opendmtq", "  metrics_path: /opendmtq/metrics", "  static_configs:",
             f'    - targets: ["{core.PUBLIC_HOST}"]']
    if who == "token":
        # The token's own file on the Prometheus side: an API token of the figures' scope (Accounts page).
        lines += ["  authorization:", "    credentials_file: /etc/prometheus/opendmtq-token"]
    return "\n".join(lines)


def monitoring_view(kept=None):
    """The Monitoring group as the card shows it: each of the four settings with its value's words, where it comes from
    and whether these pages may change it; the address, the scrape and what the figures cover. kept: what the database
    keeps of them, where the caller knows it ({} for a database that does not answer: not asked again)."""
    file_values = env_file_values()
    kept = kept_values(BEHAVIOUR) if kept is None else kept
    rows = {}
    for key in BEHAVIOUR:
        value, source = value_of(key, kept, file_values)
        words = CHOICE_WORDS[key].get(value)
        rows[key] = {"value": value, "words": t(words) if words else value, "source": source,
                     "source_words": source_words(source), "source_cell": source_cell(source),
                     "may_change": may_change(key, source),
                     "choices": [(v, t(w)) for v, w in CHOICE_WORDS[key].items()]}
    on = rows["METRICS"]["value"] != "off"
    address = metrics_address()
    # The tile: where the figures are read (or that there are none), and the logs' format and level.
    tile = {"sentence": t("mon.tile_on", address=address_words(address)) if on else t("mon.tile_off"),
            "facts": [t("mon.fact_logs", form=rows["LOG_FORMAT"]["words"], level=rows["LOG_LEVEL"]["words"])]}
    return {"on": on, "rows": rows, "address": address, "scrape": scrape_example(rows["METRICS_FROM"]["value"]),
            "state": t("mon.state_on", who=rows["METRICS_FROM"]["words"]) if on else t("mon.off"),
            "any_change": any(r["may_change"] for r in rows.values()), "tile": tile}


def save_monitoring(form):
    """The Monitoring group's Save: each of the four settings the form names (metrics, metrics_from, log_format,
    log_level) kept where it changed and these pages may change it. Returns the words of what changed, [] for nothing."""
    said = []
    fields = {"METRICS": form.get("metrics"), "METRICS_FROM": form.get("metrics_from"),
              "LOG_FORMAT": form.get("log_format"), "LOG_LEVEL": form.get("log_level")}
    moved = {}
    for key, value in fields.items():
        if value is None or value == "":
            continue
        now, source = value_of(key)
        # A setting fixed outside is shown, not sent; a value the same as now changes nothing.
        if not may_change(key, source) or str(value).strip().lower() == now:
            continue
        moved[key] = change_setting(key, value)[1]
    if "METRICS" in moved:
        said.append(t("mon.saved_on", address=metrics_address()) if moved["METRICS"] == "on" else t("mon.saved_off"))
    if "METRICS_FROM" in moved:
        said.append(t("mon.saved_from", who=t(CHOICE_WORDS["METRICS_FROM"][moved["METRICS_FROM"]])))
    if "LOG_FORMAT" in moved or "LOG_LEVEL" in moved:
        form_now, level_now = value_of("LOG_FORMAT")[0], value_of("LOG_LEVEL")[0]
        # The values' own names (Text, JSON; Info, Debug), as the rows show them.
        said.append(t("mon.saved_logs", form=tp(CHOICE_WORDS["LOG_FORMAT"].get(form_now, "mon.format_text")),
                      level=tp(CHOICE_WORDS["LOG_LEVEL"].get(level_now, "mon.level_info"))))
        apply_logging()
    return said


# ------------------------------------------------------------------------------------------------ the logs of these parts

class JsonLines(logging.Formatter):
    """A log line as one JSON object, for a collector (LOG_FORMAT=json): its time, level, part, logger and message, and
    the exception's text where it has one."""

    def format(self, record):
        out = {"time": datetime.datetime.fromtimestamp(record.created, datetime.timezone.utc).isoformat(timespec="milliseconds"),
               "level": record.levelname.lower(), "part": "admin", "logger": record.name, "message": record.getMessage()}
        if record.exc_info:
            out["error"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


# The levels LOG_LEVEL names, and the plain form these parts had before (text).
LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "warning": logging.WARNING}
_TEXT = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")


def apply_logging(form_value=None, level_value=None):
    """This process's own log lines (the admin service, the worker inside it) in the form and at the level the settings
    say now (LOG_FORMAT, LOG_LEVEL): taken at once here, a reload of this part (the registry's change). Returns (form,
    level) as applied."""
    form_value = form_value or value_of("LOG_FORMAT")[0] or "text"
    level_value = level_value or value_of("LOG_LEVEL")[0] or "info"
    level = LEVELS.get(level_value, logging.INFO)
    formatter = JsonLines() if form_value == "json" else _TEXT
    loggers = [logging.getLogger(), core.app.logger, logging.getLogger("opendmtq")]
    for logger in loggers:
        logger.setLevel(level)
        for handler in logger.handlers:
            handler.setFormatter(formatter)
    # A process with no handler of its own yet (a plain start): one on standard output, where a collector reads.
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        root.addHandler(handler)
    return form_value, level_value


# ------------------------------------------------------------------------------------------------ certificates

# The most a certificate's or a key's file may be: a long chain is a few kilobytes.
PEM_MAX = 256 * 1024
CERT_RE = re.compile(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)
KEY_RE = re.compile(r"-----BEGIN ([A-Z ]*)PRIVATE KEY-----.+?-----END \1PRIVATE KEY-----", re.S)


def short_name(parts):
    """A certificate's subject or issuer as people read it: CN=x, O=y."""
    short = {"commonName": "CN", "organizationName": "O", "organizationalUnitName": "OU", "countryName": "C",
             "localityName": "L", "stateOrProvinceName": "ST"}
    return ", ".join(f"{short.get(k, k)}={v}" for rdn in parts or () for k, v in rdn)


def day(seconds):
    """A moment as the card shows a certificate's dates: the day, in the server's zone."""
    return datetime.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d")


def describe_cert(text):
    """The first certificate of a PEM text, as the card says it: {"subject", "issuer", "names",
    "fingerprint", "begins", "ends" (Unix times)}, or None when it holds none that reads. Read with Python's own ssl, so
    that nothing new is needed for it."""
    m = CERT_RE.search(text or "")
    if not m:
        return None
    try:
        der = ssl.PEM_cert_to_DER_cert(m.group(0))
    except ValueError:
        return None
    digest = hashlib.sha256(der).hexdigest().upper()
    out = {"fingerprint": ":".join(digest[i:i + 2] for i in range(0, len(digest), 2)), "subject": "", "issuer": "",
           "names": [], "begins": None, "ends": None}
    # The subject, issuer, names and dates through the ssl module's own reader of a certificate's file; without it
    # (another Python), the fingerprint alone.
    decode = getattr(getattr(ssl, "_ssl", None), "_test_decode_cert", None)
    if decode is None:
        return out
    fd, one = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(m.group(0) + "\n")
        decoded = decode(one)
    except (ssl.SSLError, OSError, ValueError):
        return out
    finally:
        os.remove(one)
    out["subject"] = short_name(decoded.get("subject"))
    out["issuer"] = short_name(decoded.get("issuer"))
    out["names"] = [v for _, v in decoded.get("subjectAltName", ())]
    for field, name in (("begins", "notBefore"), ("ends", "notAfter")):
        try:
            out[field] = int(ssl.cert_time_to_seconds(decoded.get(name, "")))
        except (ValueError, TypeError):
            pass
    return out


def read_pem(path):
    """A PEM file's text, or None when it cannot be read (or is larger than any certificate's file)."""
    try:
        if os.path.getsize(path) > PEM_MAX:
            return None
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def fingerprint_words(fp):
    """A SHA-256 fingerprint as the pages show it ("SHA-256 AB:CD:..."), a line break allowed only after a colon (<wbr>),
    never inside a byte, in a span that breaks nowhere else (.fp)."""
    pieces = Markup(":<wbr>").join(escape(part) for part in str(fp or "").split(":"))
    return Markup('<span class="fp">{}</span>').format(t("set.fingerprint", fp=pieces))


def cert_line(path):
    """A certificate file's line on the card: "CN=x, valid until 2027-01-01" (or ended), its fingerprint, and whether it
    has ended; the words that it cannot be read otherwise. {"words", "fingerprint", "ended", "bad"}. path may be the
    certificate's own text, as a sign-in service keeps one that was uploaded."""
    kept = "-----BEGIN " in path
    text = path if kept else read_pem(path)
    # A text has no file's name to call it by.
    path = "" if kept else path
    if text is None:
        return {"words": t("set.cert_unreadable", path=path), "fingerprint": "", "ended": False, "bad": True}
    c = describe_cert(text)
    if c is None:
        return {"words": t("set.pem_not_cert", name=os.path.basename(path)), "fingerprint": "", "ended": False, "bad": True}
    ended = bool(c["ends"] and c["ends"] < time.time())
    subject = c["subject"] or os.path.basename(path)
    words = (t("set.cert_ended" if ended else "set.cert_value", subject=subject, ends=day(c["ends"])) if c["ends"]
             else subject)
    return {"words": words, "fingerprint": fingerprint_words(c["fingerprint"]), "ended": ended, "bad": ended}


def secrets_folder():
    """Where these pages keep what a form gives them that the server's parts read by path (a password's file, an
    authority's certificate, a client certificate and its key): data/secrets beside data/state, readable by its owner
    alone, as the command line keeps a typed password there (cli/opendmtq_cli/db.py keep_typed)."""
    state = os.environ.get("OPENDMTQ_STATE") or os.path.dirname(core.DB)
    return os.path.join(os.path.dirname(os.path.abspath(state)), "secrets")


def env_path(path):
    """How .env names a file these pages keep for a password's setting (DATABASE_PASSWORD_FILE and the like): relative to
    the install's folder (OPENDMTQ_ROOT) where it is in it (data/secrets/database-password), so that the folder taken to
    another place with data/ and .env still names it (the data layers read it from there: data/settings.py install_file);
    elsewhere, or with no install folder known, as it is."""
    root = os.environ.get("OPENDMTQ_ROOT", "")
    if not root:
        return path
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    except ValueError:
        # Another drive (Windows): only an absolute path names it.
        return path
    if rel == os.curdir or rel.split(os.sep)[0] == os.pardir:
        return path
    # Forward slashes on every system: PHP, Python and Docker Compose read them alike.
    return rel.replace(os.sep, "/")


def keep_secret(name, data, private=True):
    """data (bytes) kept in secrets_folder() under name, whole or not at all, readable by its owner alone when private.
    Returns its path."""
    folder = secrets_folder()
    os.makedirs(folder, exist_ok=True)
    try:
        # Nobody else lists what is kept there.
        os.chmod(folder, 0o700)
    except OSError:
        pass
    path = os.path.join(folder, name)
    temp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(temp, path)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise
    return path


def pem_from_form(form, files, field, what, prefix):
    """A certificate or a key a form gives: its upload (files[field + "_file"]) or a path on the server PC (form[field +
    "_path"]). The upload is kept in data/secrets under a name of its contents (so that a file in use is never written
    over by another's), the path is taken as it is. Returns its path, or "" when the form gives neither. Raises Refused
    (400) for one that holds no certificate (what "cert") or no private key (what "key"), or cannot be read or kept."""
    upload = files.get(field + "_file") if files else None
    typed = str(form.get(field + "_path") or "").strip()
    if upload is not None and getattr(upload, "filename", ""):
        data = upload.read(PEM_MAX + 1)
        name = os.path.basename(upload.filename) or field
        if len(data) > PEM_MAX:
            raise Refused(400, "bad_pem", t("set.pem_too_big", name=name, max=core.human(PEM_MAX)))
        text = data.decode("ascii", "replace")
        check_pem(text, what, name)
        digest = hashlib.sha256(data).hexdigest()[:12]
        try:
            return keep_secret(f"{prefix}-{digest}.{'key' if what == 'key' else 'pem'}", data, private=what == "key")
        except OSError as e:
            raise Refused(500, "not_kept", t("set.pem_not_kept", why=core.why(e))) from e
    if typed:
        text = read_pem(typed)
        if text is None:
            raise Refused(400, "bad_pem", t("set.cert_unreadable", path=typed))
        check_pem(text, what, os.path.basename(typed))
        return typed
    return ""


def check_pem(text, what, name):
    """Refused (400 bad_pem) for a text that is not what it should be: a certificate that holds none, or has ended, or
    begins later; a key that holds no private key."""
    if what == "key":
        if not KEY_RE.search(text):
            raise Refused(400, "bad_pem", t("set.pem_not_key", name=name))
        return
    c = describe_cert(text)
    if c is None:
        raise Refused(400, "bad_pem", t("set.pem_not_cert", name=name))
    now = time.time()
    if c["ends"] and c["ends"] < now:
        raise Refused(400, "bad_pem", t("set.pem_ended", name=name, ends=day(c["ends"])))
    if c["begins"] and c["begins"] > now + 300:
        raise Refused(400, "bad_pem", t("set.pem_not_yet", name=name, begins=day(c["begins"])))


def check_pair(cert, key, key_password):
    """Refused (400) when a client certificate and its key do not go together: one without the other, a key that is not
    the certificate's, an encrypted key whose password is missing or not right."""
    if bool(cert) != bool(key):
        raise Refused(400, "bad_pem", t("set.pem_pair"))
    if not cert:
        return
    text = read_pem(key) or ""
    encrypted = "ENCRYPTED" in text
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_cert_chain(cert, key, password=(key_password or "") if encrypted else None)
    except ssl.SSLError as e:
        if "KEY_VALUES_MISMATCH" in f"{getattr(e, 'reason', '')} {e}".upper():
            raise Refused(400, "bad_pem", t("set.pem_mismatch")) from e
        raise Refused(400, "bad_pem", t("set.pem_key_password" if encrypted else "set.pem_not_key",
                                        name=os.path.basename(key))) from e
    except OSError as e:
        raise Refused(400, "bad_pem", t("set.cert_unreadable", path=key)) from e


def secret_words(source_from, path=""):
    """A password's row: set (from where, never what), or none. source_from: file, env, url or ''."""
    if source_from == "file":
        return t("set.secret_file", path=path)
    if source_from == "url":
        return t("set.secret_url")
    if source_from == "env":
        return t("set.secret_set")
    return t("set.secret_none")


def command_line():
    """The install's own command line, as its words name it: ./opendmtq (Docker Compose), opendmtq (a host install),
    OpenDMTQ.exe (the Windows bundle)."""
    return {"docker": "./opendmtq", "windows": "OpenDMTQ.exe", "host": "opendmtq"}.get(install_kind(), "./opendmtq")


# ------------------------------------------------------------------------------------------------ the card

def card():
    """The Settings card's four groups, as the Server page shows them: each its own view (database_card, cache_card,
    https_card, and the Monitoring group's here)."""
    from . import cache_card, database_card, https_card
    db = database_card.view()
    # A database that does not answer is not asked again for the settings it keeps (each try waits its connect time).
    answers = db["look"].get("state") in ("ok", "read_only", "preparing", "newer")
    return {"db": db, "cache": cache_card.view(), "mon": monitoring_view(None if answers else {}),
            "https": https_card.view()}


# ------------------------------------------------------------------------------------------------ the API

@api.handler
def settings_get(args):
    """Every setting, its value and where it comes from."""
    return {"settings": listing()}


@api.handler
def settings_put(args):
    """A behaviour setting kept by these pages."""
    _, value = change_setting(args["name"], args["value"])
    if entry(args["name"])["key"] in ("LOG_FORMAT", "LOG_LEVEL"):
        apply_logging()
    return {"key": entry(args["name"])["key"], "value": value, "source": "db"}


@api.handler
def settings_delete(args):
    """A behaviour setting back to its default."""
    _, value = change_setting(args["name"], None)
    if entry(args["name"])["key"] in ("LOG_FORMAT", "LOG_LEVEL"):
        apply_logging()
    return {"key": entry(args["name"])["key"], "value": value, "source": "default"}


# The groups' own modules, with their handlers: imported here, so that api.py's HANDLER_MODULES ("settings",
# "database_card") and lifecycle.py's binding reach every one of them.
from . import cache_card, database_card, https_card  # noqa: E402,F401
