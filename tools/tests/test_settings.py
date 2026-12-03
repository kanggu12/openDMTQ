"""The Server page's Settings card (admin/settings.py, database_card.py, cache_card.py, https_card.py) and its API routes:
where each setting's value comes from on each install, the behaviour settings kept where the command line and the metrics
read them, the addresses written back as both parsers read them, the certificates' lines and refusals, the card on the
page in both languages, the Monitoring group's Save, the Database group's Test, Change and Move (a move to another SQLite
file end to end where PHP's command line is there), the landing after a move, the Cache group with no cache, the HTTPS
group on each install, and the routes of /settings, /server/database, /server/cache and /server/https.

The flows against MariaDB, PostgreSQL, Valkey and a test authority are tests/settings/run.sh's. Flask is in the tools image
only; outside it these tests are skipped (CI runs them there), as is the move where PHP's command line is not there."""

import contextlib
import html
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools import strings
from opendmtq_tools.data import cache as data_cache
from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import settings as data_settings
from tests import test_data_common as common

HAVE_FLASK = importlib.util.find_spec("flask") is not None
if HAVE_FLASK:
    from opendmtq_tools import admin, metrics
    # The card's modules, with their API handlers (api.py imports them where its HANDLER_MODULES names them).
    from opendmtq_tools.admin import api, cache_card, database_card, https_card, settings
    from opendmtq_tools.admin import setup as admin_setup

V1 = "/opendmtq/api/v1"
HOST = "192.168.1.10:8791"
# The settings the environment may hold on the machine the tests run on: none of them counts here.
OUTSIDE = ("DATABASE_", "CACHE_", "METRICS", "LOG_FORMAT", "LOG_LEVEL", "KUBERNETES_SERVICE_HOST", "OPENDMTQ_HTTPS",
           "OPENDMTQ_STATE", "OPENDMTQ_DB", "OPENDMTQ_ROOT")
PHP = shutil.which("php")
OPENSSL = shutil.which("openssl")


def make_database(path):
    """A SQLite database at the schema's version, as the migrations leave a new server's (no PHP needed)."""
    schema = common.schema_or_skip()
    db = dbm.Database.connect(data_settings.parse("sqlite:" + path), "test", create=True)
    try:
        common.make_schema(db, schema)
    finally:
        db.close()


def rows_of(path, statement, params=()):
    """What a SQLite file holds, read apart from the pages."""
    db = dbm.Database.connect(data_settings.parse("sqlite:" + path), "test")
    try:
        return [tuple(r) for r in db.rows(statement, params)]
    finally:
        db.close()


@contextlib.contextmanager
def own_handle(place):
    """The pages' own handle on the test's SQLite file, whatever DATABASE_URL names (as tools/tests/test_api.py's
    a_network_database keeps it): only the Settings card is told of a network database there."""
    real_pool = admin.core.pool
    own = data_settings.parse("sqlite:" + place.db)
    with mock.patch.object(admin.core, "pool", lambda settings=None: real_pool(settings or own)):
        yield


def place_words(lang, key):
    """A line of the pages' table in lang, as the page shows it (HTML)."""
    return strings.STRINGS[lang][key]


class Place:
    """A server for the card: its database made from the schema (SQLite), the folders it keeps, and the install it is:
    host (a host install whose .env and run folder these pages have), docker or kubernetes. The machine's own settings in
    the environment are taken out for the test; a signed-in test client."""

    def __init__(self, kind="host", env=None):
        self.kind = kind
        self.env = dict(env or {})
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for d in ("data/state", "data/backups", "data/custom", "data/apk/out", "run", "https"):
            os.makedirs(self.path(d))
        make_database(self.db)
        self.write(".env", f"PUBLIC_HOST={HOST}\nLISTEN_PORT=8791\nADMIN_PASSWORD=pw\n")

    @property
    def db(self):
        return self.path("data/state/dmtq.db3")

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, text):
        with open(self.path(rel), "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, rel):
        with open(self.path(rel), encoding="utf-8") as f:
            return f.read()

    def env_file(self):
        """.env as name to value."""
        out = {}
        for line in self.read(".env").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                out[key.strip()] = value
        return out

    def __enter__(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(OUTSIDE)}
        env.update({"OPENDMTQ_STATE": self.path("data/state"), "OPENDMTQ_HTTPS": self.path("https")})
        if self.kind == "kubernetes":
            env["KUBERNETES_SERVICE_HOST"] = "10.0.0.1"
        env.update(self.env)
        host = self.kind == "host"
        self._patches = [
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.multiple(admin.core, DB=self.db, PUBLIC_HOST=HOST, PASSWORD="pw", BACKUPS=self.path("data/backups"),
                                APK=self.path("data/apk"), server_health=lambda fresh=False: None),
            mock.patch.multiple(admin_setup, HOST_INSTALL=host, ENV_FILE=self.path(".env") if host else "",
                                RUN_DIR=self.path("run") if host else "", IN_KUBERNETES=self.kind == "kubernetes"),
            mock.patch.object(admin.songs, "CUSTOM", self.path("data/custom")),
            # A page's form waits for its job long enough on any machine.
            mock.patch.object(admin.jobs, "PAGE_WAIT", 30),
        ]
        if hasattr(admin.core, "SETTINGS"):
            self._patches.append(mock.patch.object(admin.core, "SETTINGS", self.path("data/state/admin-settings.json")))
        for p in self._patches:
            p.start()
        self.client = admin.app.test_client()
        return self

    def sign_in(self):
        r = self.client.post("/opendmtq/admin/login", data={"name": "admin", "password": "pw"})
        assert r.status_code == 302, r.status_code
        with self.client.session_transaction(path="/opendmtq/admin/") as sess:
            self.csrf = sess.get("csrf", "")
        if not self.csrf:
            self.client.get("/opendmtq/admin/server")
            with self.client.session_transaction(path="/opendmtq/admin/") as sess:
                self.csrf = sess["csrf"]
        return self.csrf

    def token(self, scope="write"):
        """An API token of the owner's."""
        with admin.app.test_request_context():
            _, token = admin.tokens.make("settings test", scope, ("admin", True, None))
        return token

    def ask(self, method, path, token, **kw):
        return self.client.open(V1 + path, method=method, headers={"Authorization": "Bearer " + token}, **kw)

    def page(self, lang="en"):
        self.client.set_cookie("opendmtq_lang", lang, path="/")
        r = self.client.get("/opendmtq/admin/server")
        assert r.status_code == 200, r.status_code
        return r.get_data(as_text=True)

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()
        return False


def openssl(folder, *args):
    subprocess.run(["openssl", *args], cwd=folder, check=True, capture_output=True)


def certificates(folder):
    """A test authority, a server certificate it signed (names db.example.test and 192.168.1.20, ten days), an ended one,
    an unrelated key, and the server's key encrypted under a password: made with openssl for each test that needs them."""
    openssl(folder, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "30",
            "-subj", "/CN=Settings Test CA/O=OpenDMTQ tests")
    openssl(folder, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "client.key", "-out", "client.csr", "-subj",
            "/CN=odq_x509")
    with open(os.path.join(folder, "ext"), "w", encoding="ascii") as f:
        f.write("subjectAltName=DNS:db.example.test,IP:192.168.1.20\n")
    openssl(folder, "x509", "-req", "-in", "client.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out",
            "client.pem", "-days", "10", "-extfile", "ext")
    # One that has ended: signed by the authority with its days in 2020 (openssl ca takes the dates; x509 has no such
    # option before OpenSSL 3.4).
    with open(os.path.join(folder, "ca.cnf"), "w", encoding="ascii") as f:
        f.write("[ca]\ndefault_ca = test\n[test]\ndatabase = index.txt\nnew_certs_dir = .\nserial = serial\n"
                "default_md = sha256\npolicy = any\n[any]\ncommonName = supplied\n")
    open(os.path.join(folder, "index.txt"), "w").close()
    with open(os.path.join(folder, "serial"), "w", encoding="ascii") as f:
        f.write("1000\n")
    openssl(folder, "ca", "-batch", "-config", "ca.cnf", "-cert", "ca.pem", "-keyfile", "ca.key", "-in", "client.csr",
            "-out", "ended.pem", "-notext", "-startdate", "20200101000000Z", "-enddate", "20200102000000Z")
    openssl(folder, "genrsa", "-out", "other.key", "2048")
    openssl(folder, "pkey", "-in", "client.key", "-aes256", "-passout", "pass:sekrit", "-out", "client-enc.key")
    return {name: os.path.join(folder, name) for name in ("ca.pem", "client.pem", "client.key", "ended.pem", "other.key",
                                                          "client-enc.key")}


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class WhereValuesComeFrom(unittest.TestCase):
    """ADM-440, ADM-441: the registry, and the source of each setting on each install."""

    def test_the_registry_names_what_the_card_shows(self):
        # ADM-440: the settings' file both layers and the command line read, every behaviour setting with its choices.
        with Place():
            keys = [s["key"] for s in settings.registry()]
            for key in settings.BEHAVIOUR + ("DATABASE_URL", "CACHE_URL", "DATABASE_PASSWORD_FILE", "CACHE_KEY_PASSWORD"):
                self.assertIn(key, keys)
            for key in settings.BEHAVIOUR:
                self.assertEqual(sorted(settings.entry(key)["choices"]), sorted(settings.CHOICE_WORDS[key]), key)

    def test_the_behaviour_settings_without_the_registrys_file(self):
        # ADM-459: a tools image without server/schema (before the images copy it): the four behaviour settings keep their
        # defaults and choices, the card shows them, and Save keeps them.
        with Place() as place, mock.patch.object(settings, "registry_path", lambda: place.path("no/settings.json")):
            self.assertEqual([s["key"] for s in settings.registry()], list(settings.BEHAVIOUR))
            self.assertEqual(settings.value_of("METRICS_FROM"), ("lan", "default"))
            csrf = place.sign_in()
            self.assertIn("<td>Who may read them</td><td>The server PC and the local network</td>", place.page())
            r = place.client.post("/opendmtq/admin/server/settings/monitoring", follow_redirects=True,
                                  data={"csrf": csrf, "metrics": "on", "metrics_from": "local", "log_format": "text"})
            self.assertIn("Who may read the figures now: The server PC only.", r.get_data(as_text=True))

    def test_each_source_on_each_install(self):
        # ADM-441: .env on a host install (handed to the parts in their environment too), the environment where .env does
        # not have it, Docker Compose's environment as .env's, the chart's on Kubernetes, these pages, the default.
        with Place("host", env={"DATABASE_URL": "postgres://u@h/n", "METRICS": "off"}) as place:
            place.write(".env", place.read(".env") + "DATABASE_URL=postgres://u@h/n\n")
            self.assertEqual(settings.outer_source("DATABASE_URL"), "env_file")
            self.assertEqual(settings.outer_source("METRICS"), "env")
            self.assertEqual(settings.outer_source("CACHE_URL"), None)
            self.assertEqual(settings.value_of("METRICS"), ("off", "env"))
            self.assertFalse(settings.may_change("METRICS", "env"))
            # A connection setting in .env: these pages change it (they write .env) where the program restarts the parts.
            self.assertTrue(settings.may_change("DATABASE_URL", "env_file"))
        with Place("docker", env={"CACHE_URL": "redis://cache:6379/0"}):
            self.assertEqual(settings.outer_source("CACHE_URL"), "env_file")
            self.assertFalse(settings.may_change("CACHE_URL", "env_file"))
        with Place("kubernetes", env={"DATABASE_URL": "postgres://u@h/n"}):
            self.assertEqual(settings.outer_source("DATABASE_URL"), "helm")
        with Place("host"):
            settings.keep("LOG_LEVEL", "debug")
            self.assertEqual(settings.value_of("LOG_LEVEL"), ("debug", "db"))
            self.assertEqual(settings.value_of("LOG_FORMAT"), ("text", "default"))
            # ADM-460: each place one short word in the rows' last cell, the default too, in both languages.
            places = ("env_file", "env", "helm", "db", "default", None)
            self.assertEqual([str(settings.source_cell(p)) for p in places],
                             [".env", "Environment", "Helm", "This page", "Default", "Default"])
            with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=ko"}):
                self.assertEqual([str(settings.source_cell(p)) for p in places],
                                 [".env", "환경 변수", "Helm", "이 페이지", "기본값", "기본값"])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class BehaviourSettings(unittest.TestCase):
    """ADM-442, ADM-443: the Monitoring group's settings kept in ServerState, as ./opendmtq settings and metrics.py read
    them; refusals."""

    def test_kept_as_the_command_line_and_the_figures_read_them(self):
        with Place() as place:
            changed, value = settings.change_setting("metrics_from", "token")
            self.assertEqual((changed, value), (True, "token"))
            # The row's form: name = the key, value = its JSON text (metrics.setting reads that).
            self.assertEqual(rows_of(place.db, "SELECT value FROM ServerState WHERE name = ?", ("METRICS_FROM",)),
                             [('"token"',)])
            opened = lambda: dbm.Database.connect(data_settings.parse("sqlite:" + place.db), "test")
            self.assertEqual(metrics.setting("METRICS_FROM", "lan", opened), "token")
            # Back to the default: the row goes.
            self.assertEqual(settings.change_setting("METRICS_FROM", None), (True, "lan"))
            self.assertEqual(rows_of(place.db, "SELECT value FROM ServerState WHERE name = ?", ("METRICS_FROM",)), [])
            # The same value again changes nothing.
            settings.change_setting("METRICS", "off")
            self.assertEqual(settings.change_setting("METRICS", "off"), (False, "off"))

    def test_refused_where_another_place_sets_it_or_it_is_no_such_setting(self):
        with Place(env={"LOG_FORMAT": "json"}):
            with self.assertRaises(admin.core.Refused) as e:
                settings.change_setting("LOG_FORMAT", "text")
            self.assertEqual((e.exception.status, e.exception.code, e.exception.extra.get("source")), (409, "setting_fixed", "env"))
            with self.assertRaises(admin.core.Refused) as e:
                settings.change_setting("LOG_LEVEL", "loud")
            self.assertEqual((e.exception.status, e.exception.code), (400, "bad_value"))
            with self.assertRaises(admin.core.Refused) as e:
                settings.change_setting("CACHE_URL", "redis://x")
            self.assertEqual((e.exception.status, e.exception.code), (409, "connection"))
            with self.assertRaises(admin.core.Refused) as e:
                settings.change_setting("NOT_A_SETTING", "x")
            self.assertEqual((e.exception.status, e.exception.code), (404, "no_setting"))

    def test_the_logs_of_this_part_take_the_form_at_once(self):
        # ADM-443: LOG_FORMAT json makes this process's log lines JSON objects, LOG_LEVEL its level.
        with Place():
            import logging
            handler = logging.StreamHandler()
            logger = logging.getLogger("opendmtq")
            logger.addHandler(handler)
            try:
                settings.change_setting("LOG_FORMAT", "json")
                settings.change_setting("LOG_LEVEL", "warning")
                self.assertEqual(settings.apply_logging(), ("json", "warning"))
                record = logging.LogRecord("opendmtq.test", logging.WARNING, __file__, 1, "a %s line", ("test",), None)
                line = json.loads(handler.formatter.format(record))
                self.assertEqual((line["level"], line["message"], line["part"]), ("warning", "a test line", "admin"))
                self.assertEqual(logger.level, logging.WARNING)
            finally:
                logger.removeHandler(handler)
                settings.change_setting("LOG_FORMAT", None)
                settings.change_setting("LOG_LEVEL", None)
                settings.apply_logging()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class Addresses(unittest.TestCase):
    """ADM-444: an address the card writes into .env reads back the same through both data layers' rules."""

    def test_database_addresses(self):
        for url in ("postgres://opendmtq@192.168.1.20:5432/opendmtq",
                    "mysql://odq%40x@db.example.test:3307/odq?tls=verify&ca=/srv/certs%20x/ca.pem&connect_timeout=9",
                    "mariadb://u@[fd00::2]:3306/n?tls=on&cert=/c/client.pem&key=/c/client.key&statement_timeout=0",
                    "postgres://u@h:5432/n?schema=odq&lock_timeout=7"):
            s = data_settings.parse(url)
            again = data_settings.parse(database_card.url_of(s))
            for field in ("dialect", "host", "port", "name", "user", "tls", "ca", "cert", "key", "schema", "connect_timeout",
                          "lock_timeout", "statement_timeout"):
                self.assertEqual(getattr(again, field), getattr(s, field), (url, field))
        # A password kept in the address only where it was there.
        s = data_settings.parse("mysql://u:p%40ss@h/n")
        self.assertNotIn("p%40ss", database_card.url_of(s))
        self.assertEqual(data_settings.parse(database_card.url_of(s, password=s.password)).password, "p@ss")

    def test_cache_addresses(self):
        for url in ("redis://192.168.1.30:6379/0", "rediss://opendmtq@cache.example.test:6380/2?prefix=odq2:",
                    "rediss://h/1?tls=on&ca=/x/ca.pem&cert=/x/c.pem&key=/x/c.key"):
            s = data_cache.parse(url)
            again = data_cache.parse(cache_card.url_of(s))
            for field in ("host", "port", "db", "user", "tls", "ca", "cert", "key", "prefix"):
                self.assertEqual(getattr(again, field), getattr(s, field), (url, field))


@unittest.skipUnless(HAVE_FLASK and OPENSSL, "needs Flask and openssl (in the tools image)")
class Certificates(unittest.TestCase):
    """ADM-445: what the card says of a certificate, and what it refuses."""

    def test_lines_and_refusals(self):
        with Place() as place, tempfile.TemporaryDirectory() as folder:
            files = certificates(folder)
            with admin.app.test_request_context():
                text = {}
                for name, path in files.items():
                    with open(path, encoding="ascii") as f:
                        text[name] = f.read()
                c = settings.describe_cert(text["client.pem"])
                self.assertEqual(c["subject"], "CN=odq_x509")
                self.assertEqual(c["issuer"], "CN=Settings Test CA, O=OpenDMTQ tests")
                self.assertEqual(c["names"], ["db.example.test", "192.168.1.20"])
                self.assertRegex(c["fingerprint"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
                line = settings.cert_line(files["client.pem"])
                self.assertIn("CN=odq_x509, valid until", str(line["words"]))
                self.assertFalse(line["bad"])
                # ADM-468: the fingerprint breaks only after a colon, never inside a byte (before: anywhere, "75:9" over "B").
                pieces = c["fingerprint"].split(":")
                self.assertEqual(str(line["fingerprint"]),
                                 '<span class="fp">SHA-256 ' + ":<wbr>".join(pieces) + "</span>")
                self.assertEqual(str(settings.fingerprint_words("AB:CD:E<F")), '<span class="fp">SHA-256 AB:<wbr>CD:<wbr>E&lt;F</span>')
                ended = settings.cert_line(files["ended.pem"])
                self.assertTrue(ended["bad"])
                self.assertIn("ended on 2020-01-0", str(ended["words"]))
                # A key where a certificate was asked for, an ended one, a key that is not the certificate's, an
                # encrypted key without its password and with it.
                for pem, what, words in ((text["client.key"], "cert", "holds no certificate"),
                                         (text["ended.pem"], "cert", "ended on"),
                                         (text["client.pem"], "key", "holds no private key")):
                    with self.assertRaises(admin.core.Refused) as e:
                        settings.check_pem(pem, what, "x.pem")
                    self.assertIn(words, str(e.exception.words))
                with self.assertRaises(admin.core.Refused) as e:
                    settings.check_pair(files["client.pem"], files["other.key"], "")
                self.assertIn("not the certificate's", str(e.exception.words))
                with self.assertRaises(admin.core.Refused) as e:
                    settings.check_pair(files["client.pem"], files["client-enc.key"], "")
                self.assertIn("encrypted", str(e.exception.words))
                settings.check_pair(files["client.pem"], files["client-enc.key"], "sekrit")
                # An upload is kept in data/secrets under a name of its contents, its key readable by its owner alone.
                from werkzeug.datastructures import FileStorage, MultiDict
                with open(files["client.key"], "rb") as f:
                    upload = MultiDict({"key_file": FileStorage(f, filename="client.key")})
                    kept = settings.pem_from_form({}, upload, "key", "key", "database-key")
                self.assertTrue(kept.startswith(place.path("data/secrets/database-key-")))
                if os.name == "posix":
                    self.assertEqual(os.stat(kept).st_mode & 0o077, 0)


@unittest.skipUnless(HAVE_FLASK and OPENSSL and PHP, "needs Flask, openssl and PHP's command line (the tools image with "
                                                     "the server's check)")
class HttpsCheck(unittest.TestCase):
    """ADM-455: a certificate of the owner's held to what the server's HTTPS takes (server/edge/check.php), said in the
    group's words: one that passes with what it is, and each refusal."""

    def test_check(self):
        with Place("docker") as place, tempfile.TemporaryDirectory() as folder:
            if https_card.check_command() is None:
                self.skipTest("no server/edge/check.php beside these tools")
            files = certificates(folder)
            # A certificate for the server's address (192.168.1.10), signed by the test authority.
            with open(os.path.join(folder, "srv.ext"), "w", encoding="ascii") as f:
                f.write("subjectAltName=DNS:play.example.test,IP:192.168.1.10\n")
            openssl(folder, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "srv.key", "-out", "srv.csr", "-subj",
                    "/CN=play.example.test")
            openssl(folder, "x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
                    "-out", "srv.pem", "-days", "10", "-extfile", "srv.ext")
            path = lambda name: os.path.join(folder, name)
            with admin.app.test_request_context():
                good = https_card.check({"cert_path": path("srv.pem"), "key_path": path("srv.key"), "ca_path": files["ca.pem"]})
                self.assertTrue(good["ok"], good)
                self.assertEqual((good["certificate"]["subject"], good["certificate"]["names"], good["certificate"]["authority"]),
                                 ("CN=play.example.test", ["play.example.test", "192.168.1.10"], "owner"))
                self.assertIn("This certificate can be used: CN=play.example.test, issued by CN=Settings Test CA", str(good["words"]))
                # ADM-468: its fingerprint in the check's words breaks only after a colon (before: anywhere in a byte).
                fp = good["certificate"]["fingerprint"]
                self.assertRegex(fp, r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
                self.assertIn("SHA-256 " + ":<wbr>".join(fp.split(":")) + ".", str(good["words"]))
                for given, why, words in (
                        ({"cert_path": files["client.pem"], "key_path": files["client.key"], "ca_path": files["ca.pem"]},
                         "names", "its names do not cover the server's address, 192.168.1.10"),
                        ({"cert_path": path("srv.pem"), "key_path": files["other.key"], "ca_path": files["ca.pem"]},
                         "key_mismatch", "the key is not the certificate's"),
                        ({"cert_path": path("srv.pem"), "key_path": files["client-enc.key"]}, "key_encrypted",
                         "the server's HTTPS takes a key without a password"),
                        ({"cert_path": path("srv.pem"), "key_path": path("srv.key")}, "chain", "the chain does not end"),
                        ({"cert_path": files["client.key"], "key_path": path("srv.key")}, "not_certificate", "holds none")):
                    out = https_card.check(given)
                    self.assertEqual((out["ok"], out["why"]), (False, why), given)
                    self.assertIn(words, str(out["words"]), given)
            # The same through the page's form, in place, and through the API.
            place.sign_in()
            r = place.client.post("/opendmtq/admin/server/settings/https/check", follow_redirects=True,
                                  data={"csrf": place.csrf, "cert_path": path("srv.pem"), "key_path": path("srv.key"),
                                        "ca_path": files["ca.pem"]})
            self.assertIn("This certificate can be used:", r.get_data(as_text=True))
            self.assertIn("SHA-256 " + ":<wbr>".join(fp.split(":")) + ".", r.get_data(as_text=True))
            r = place.ask("POST", "/server/https/check", place.token(), json={"cert": path("srv.pem"), "key": files["other.key"]})
            self.assertEqual((r.status_code, r.get_json()["ok"], r.get_json()["why"]), (200, False, "key_mismatch"))
            # The API's words as plain text: the fingerprint whole, none of the page's breaks.
            r = place.ask("POST", "/server/https/check", place.token(), json={"cert": path("srv.pem"), "key": path("srv.key"),
                                                                            "ca": files["ca.pem"]})
            self.assertIn(f"SHA-256 {fp}.", r.get_json()["message"])
            self.assertNotIn("<wbr>", r.get_json()["message"])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class TheCard(unittest.TestCase):
    """ADM-446 to ADM-450: the card on the Server page, its Monitoring Save, the Database group's Test, the groups where
    the command line changes them."""

    def test_the_figures_address_breaks_only_after_a_slash(self):
        # ADM-509: on a phone the Monitoring tile split "metr|ics" when its address did not fit a line whole (a LAN
        # address of 14 characters): a line may break after a slash of its path, and nowhere inside a word.
        with Place() as place:
            place.sign_in()
            for lang, words in (("en", "Figures at "), ("ko", "지표 주소: ")):
                html = place.page(lang)
                tile = re.search(r'<article class="set-tile" id="set-mon"[\s\S]*?</article>', html).group(0)
                self.assertIn(f'<p class="tile-sum">{words}http://{HOST}/<wbr>opendmtq/<wbr>metrics</p>', tile)

    def test_four_groups_in_both_languages(self):
        # ADM-446: the database's rows (SQLite, as a new server has it), the cache's none, monitoring's rows with their
        # sources and its scrape at this server's address, HTTPS on a host install; every line in the page's language.
        with Place() as place:
            place.sign_in()
            html = place.page("en")
            for words in ("Settings", "Database", "Connected", "SQLite, a file on the server PC", "Cache", "Not used", "Monitoring",
                          "On: The server PC and the local network", f"http://{HOST}/opendmtq/metrics", f'targets: [&#34;{HOST}&#34;]',
                          '<td class="set-from">Default</td>', "HTTPS", "This install answers on plain HTTP alone",
                          "Change the database", "Turn on a cache", "Set the figures"):
                self.assertIn(words, html)
            self.assertEqual(len(re.findall(r'class="set-tile"', html)), 4)
            ko = place.page("ko")
            for words in ("설정", "데이터베이스", "연결됨", "SQLite, 서버 PC의 파일", "캐시", "쓰지 않음", "모니터링",
                          "켜짐: 서버 PC와 로컬 네트워크", '<td class="set-from">기본값</td>', "이 설치는 일반 HTTP로만 응답합니다",
                          "데이터베이스 바꾸기", "캐시 켜기", "지표 설정"):
                self.assertIn(words, ko)
            # One primary button on the page as it shows: the repair's; each sheet's main button shows only with its sheet.
            outside = re.sub(r'<dialog class="sheet".*?</dialog>', "", html, flags=re.S)
            self.assertEqual(outside.count("btn-primary"), 1)

    def test_each_line_says_one_thing_in_the_products_words(self):
        # ADM-460: the card's lead holds what the card holds and no more; each row's source one quiet word; the cache's
        # state with no replicas in it; the scrape's, the logs' format's and level's names as a Korean product names them;
        # one word for the figures in Korean (지표).
        with Place() as place:
            place.sign_in()
            html, ko = place.page("en"), place.page("ko")
            self.assertIn('<p class="lead">Where the server keeps its data and its cache, who reads its figures, and how it '
                          'answers HTTPS.</p>', html)
            self.assertIn('<p class="lead">서버가 데이터와 캐시를 두는 곳, 지표를 읽을 수 있는 곳, HTTPS로 응답하는 방식입니다.</p>', ko)
            for page, words in ((html, {"", ".env", "Environment", "Helm", "This page", "Default"}),
                                (ko, {"", ".env", "환경 변수", "Helm", "이 페이지", "기본값"})):
                cells = set(re.findall(r'<td class="set-from">(.*?)</td>', page))
                self.assertTrue(cells and cells <= words, cells)
            self.assertIn('<p class="set-state"><span class="lamp off"></span><span>Not used</span></p>', html)
            self.assertIn('<p class="set-state"><span class="lamp off"></span><span>쓰지 않음</span></p>', ko)
            self.assertNotIn("replica", html)
            self.assertNotIn("복제본", ko)
            for page, names in ((html, ("<span>Scrape example</span>", "<td>Log format</td><td>Text</td>",
                                        "<td>Log level</td><td>Info</td>")),
                                (ko, ("<span>수집 설정 예시</span>", "<td>로그 형식</td><td>텍스트</td>", "<td>로그 수준</td><td>정보</td>"))):
                for name in names:
                    self.assertIn(name, page)
            # No name made of two (the logs' "Logs · Form" was): the card's rows each name one thing.
            for page in (html, ko):
                self.assertNotIn(" · ", page[page.index('id="settings"'):page.index('id="repair"')])
        from opendmtq_tools import strings_settings
        korean = strings_settings.STRINGS["ko"]
        self.assertEqual([k for k, v in korean.items() if "수치" in v or "시험" in v], [])
        self.assertIn("지표", korean["mon.lead"])
        # The database's time limits by the names a database gives them (a lock's wait, a query), as the logs' are.
        english = strings_settings.STRINGS["en"]
        self.assertEqual((english["db.timeouts_value"], korean["db.timeouts_value"]),
                         ("connecting {connect} s, waiting for a lock {lock} s, a query {statement} s",
                          "연결 {connect}초, 잠금 대기 {lock}초, 쿼리 {statement}초"))
        self.assertEqual((korean["db.field_lock"], korean["db.field_statement"]), ("잠금 대기(초)", "쿼리(초)"))

    def test_the_move_form_reads_as_its_kind(self):
        # ADM-461: the move's own button says what it does (Move), not the words of the button that opened it; the address
        # and its port side by side, the port's field its own; the whole address's example the kind's (mariadb:// first, as
        # MySQL or MariaDB comes first; admin.js swaps it); the encryption's modes from none to the most, the default
        # marked; the cache's Use the same way. Each step's own action is its sheet's main button, shown with it.
        with Place() as place:
            place.sign_in()
            for lang, opener, go, default in (("en", "Change the database", "Move", "Default"),
                                              ("ko", "데이터베이스 바꾸기", "옮기기", "기본값")):
                page = place.page(lang)
                move = page[page.index('id="db-move-form"'):page.index('id="sheet-cache"')]
                self.assertIn(f'data-sheet="sheet-db" aria-haspopup="dialog">{opener}</a>', page)
                self.assertIn(f'data-go="{go}"', move)
                self.assertIn(f'<div class="go-inline"><button class="btn btn-primary">{go}</button></div>', move)
                self.assertNotIn(f">{opener}</button>", move)
                self.assertRegex(move, r'<div class="field-pair"><div class="field grow"><label for="db-m-host">.*?</div>'
                                       r'<div class="field port"><label for="db-m-port">')
                self.assertIn('placeholder="mariadb://user@host/name" data-examples="mariadb://user@host/name '
                              'postgres://user@host/name"', move)
                self.assertEqual(re.findall(r'name="kind" value="(\w+)"', move), ["mysql", "pgsql", "sqlite"])
                self.assertEqual(re.findall(r'name="tls" value="(\w+)"', move), ["off", "prefer", "on", "verify"])
                self.assertIn(f'value="prefer" checked data-fact="{place_words(lang, "db.tls_prefer")}"><span>'
                              f'{place_words(lang, "db.tls_pill_prefer")} <small>{default}</small></span>', move)
                self.assertEqual(move.count(f"<small>{default}</small>"), 1)
                cache = page[page.index('id="cache-use-form"'):page.index('id="sheet-mon"')]
                self.assertEqual(re.findall(r'name="tls" value="(\w+)"', cache), ["off", "on", "verify"])
                self.assertIn(f'value="off" checked data-fact="{place_words(lang, "db.tls_off")}"><span>'
                              f'{place_words(lang, "db.tls_pill_off")} <small>{default}</small></span>', cache)
                self.assertIn(f'<button class="btn btn-primary">{place_words(lang, "cache.use_go")}</button>', cache)

    def test_the_overview_says_what_is_in_use_and_opens_each_change(self):
        # ADM-465: four tiles, each its drawn mark, its name and lamp, one sentence of what is in use, at most two facts and
        # the one button that opens its change in a sheet docked to the window's right edge; Details only where they add
        # something (the cache with none set has none; HTTPS on a host install neither). Before: rows of every setting and
        # panels of fields under each group.
        with Place() as place:
            place.sign_in()
            for lang, sentence, facts, goes in (
                    ("en", "A file on the server PC (SQLite), ", "0 plays, 0 players",
                     ("Change the database", "Turn on a cache", "Set the figures")),
                    ("ko", "서버 PC의 파일(SQLite), ", "플레이 0회, 플레이어 0명", ("데이터베이스 바꾸기", "캐시 켜기", "지표 설정"))):
                page = place.page(lang)
                tiles = re.findall(r'<article class="set-tile" id="(set-\w+)".*?</article>', page, re.S)
                self.assertEqual(tiles, ["set-db", "set-cache", "set-mon", "set-https"])
                db_tile = re.search(r'<article class="set-tile" id="set-db".*?</article>', page, re.S).group(0)
                self.assertIn('<use href="#set-ico-db"></use>', db_tile)
                self.assertIn(f'<p class="tile-sum">{sentence}', db_tile)
                self.assertIn(f"<li>{facts}</li>", db_tile)
                for sheet, words in zip(("sheet-db", "sheet-cache", "sheet-mon"), goes):
                    self.assertIn(f'data-sheet="{sheet}" aria-haspopup="dialog">{words}</a>', page)
                    self.assertIn(f'<dialog class="sheet" id="{sheet}"', page)
                self.assertEqual(re.findall(r'aria-controls="(set-\w+)-more-wrap"', page), ["set-db", "set-mon"])
                for tile in re.findall(r'<article class="set-tile".*?</article>', page, re.S):
                    self.assertLessEqual(len(re.findall(r'<li>', tile)), 2)

    def test_a_check_asked_by_a_step_comes_back_as_its_checklist(self):
        # ADM-466: the check a flow's step runs (step=check) says nothing at the foot of the screen; the page's next look
        # draws it in that step's checklist, item by item along the connection's path: passed, stopped there with why in
        # plain words, not reached. Before: one sentence at the foot of the screen.
        with Place() as place:
            csrf = place.sign_in()
            fields = {"csrf": csrf, "which": "move", "kind": "pgsql", "host": "127.0.0.1", "port": "9", "name": "odq",
                      "user": "odq", "step": "check"}
            for lang, reach, why in (("en", "Reaches the server", "nothing answers at 127.0.0.1:9"),
                                     ("ko", "서버에 연결", "127.0.0.1:9에서 응답하는 곳이 없습니다")):
                place.client.set_cookie("opendmtq_lang", lang, path="/")
                page = place.client.post("/opendmtq/admin/server/settings/db/test", data=fields,
                                         follow_redirects=True).get_data(as_text=True)
                self.assertNotIn('class="flash', page)
                region = re.search(r'<div class="check-wrap" id="db-move-check".*?</div>', page, re.S).group(0)
                self.assertIn('data-ok="0"', region)
                self.assertEqual(re.findall(r'<li class="c-(\w+)">', region), ["bad", "skip", "skip", "skip", "skip"])
                self.assertIn(f'<span class="what">{reach}</span><span class="note">{why}</span>', region)
                # Drawn once: the next look shows the step's items waiting again.
                again = place.page(lang)
                self.assertNotIn('data-ok="0"', re.search(r'<div class="check-wrap" id="db-move-check".*?</div>', again, re.S).group(0))
            # A file on this PC: its version and what is there, passed.
            place.client.set_cookie("opendmtq_lang", "en", path="/")
            page = place.client.post("/opendmtq/admin/server/settings/db/test", follow_redirects=True, data={
                "csrf": csrf, "which": "move", "kind": "sqlite", "file": place.path("data/state/other.db3"),
                "step": "check"}).get_data(as_text=True)
            region = re.search(r'<div class="check-wrap" id="db-move-check".*?</div>', page, re.S).group(0)
            self.assertIn('data-ok="1"', region)
            self.assertEqual(re.findall(r'<li class="c-(\w+)">', region), ["ok", "ok"])
            # The checklist's items in the connection's order, each reason stopping at its own.
            for why, stop in (("refused", 0), ("certificate", 1), ("login", 2), ("client_cert_needed", 2), ("old", 3),
                              ("privileges", 4), ("other_data", 4)):
                with admin.app.test_request_context():
                    items = database_card.checklist({"ok": False, "why": why, "dialect": "pgsql"}, {"dialect": "pgsql"})
                self.assertEqual([i["state"] for i in items], ["ok"] * stop + ["bad"] + ["skip"] * (4 - stop), why)
            with admin.app.test_request_context():
                items = database_card.checklist({"ok": True, "dialect": "mysql", "version": "12.3.3", "ms": 4, "has_data": True},
                                                {"dialect": "mysql", "user": "odq", "tls": "verify"})
            self.assertEqual([(i["state"], i["note"]) for i in items],
                             [("ok", "4 ms"), ("ok", "On, its certificate checked"), ("ok", "As odq"), ("ok", "MySQL 12.3.3"),
                              ("ask", "Holds another OpenDMTQ server's data")])

    def test_monitoring_save_says_what_changed(self):
        # ADM-447: kept, said in the page's words, nothing changed said so too; a setting the environment sets shows its
        # value and source and no field.
        with Place(env={"LOG_LEVEL": "debug"}) as place:
            csrf = place.sign_in()
            r = place.client.post("/opendmtq/admin/server/settings/monitoring", follow_redirects=True,
                                  data={"csrf": csrf, "metrics": "on", "metrics_from": "token", "log_format": "json"})
            html = r.get_data(as_text=True)
            self.assertIn("Who may read the figures now: Anywhere, with an API token that reads figures.", html)
            self.assertIn("From now on the log format is JSON and the log level Debug.", html)
            self.assertEqual(settings.value_of("METRICS_FROM"), ("token", "db"))
            # The level the environment sets: its choice shown, held, with where it is set.
            self.assertIn('name="log_level" value="debug" checked disabled', html)
            self.assertIn("<p class=\"meta\">Set in the environment.</p>", html)
            r = place.client.post("/opendmtq/admin/server/settings/monitoring", follow_redirects=True,
                                  data={"csrf": csrf, "metrics": "on", "metrics_from": "token", "log_format": "json"})
            self.assertIn("Nothing changed.", r.get_data(as_text=True))
            # The scrape for a token's figures names the token's file.
            self.assertIn("credentials_file: /etc/prometheus/opendmtq-token", r.get_data(as_text=True))
            settings.apply_logging("text", "info")

    def test_a_new_password_never_takes_the_running_servers_file(self):
        # ADM-541: the server that runs until the restart a move or a change asks for reads the password's file its start
        # named (each new connection reads it again): a new password goes into a file of its own, the running one's stays
        # as it was until the next change, which takes out the files neither .env nor the running server names (before:
        # written over in place, so the old database got the new database's password between the switch and the restart:
        # "password authentication failed", the pages saying the database was missing or damaged meanwhile).
        target = data_settings.parse("postgres://odq@192.0.2.20:5432/odq")
        with Place() as place, mock.patch.dict(os.environ, {"OPENDMTQ_ROOT": place.root}):
            database_card.write_env(target, "first-pass", None)
            first = place.env_file()["DATABASE_PASSWORD_FILE"]
            # The server started with it (its environment names it), then a move to another database's password.
            with mock.patch.dict(os.environ, {"DATABASE_PASSWORD_FILE": first}):
                database_card.write_env(target, "second-pass", None)
                second = place.env_file()["DATABASE_PASSWORD_FILE"]
                self.assertNotEqual(first, second)
                self.assertEqual(place.read(first), "first-pass\n")
                self.assertEqual(place.read(second), "second-pass\n")
            # Started again on the second; a third: the first goes, the running one stays.
            with mock.patch.dict(os.environ, {"DATABASE_PASSWORD_FILE": second}):
                database_card.write_env(target, "third-pass", None)
            third = place.env_file()["DATABASE_PASSWORD_FILE"]
            self.assertFalse(os.path.exists(place.path(first)))
            self.assertEqual((place.read(second), place.read(third)), ("second-pass\n", "third-pass\n"))
            self.assertEqual(sorted(os.listdir(place.path("data/secrets"))), sorted(os.path.basename(p) for p in (second, third)))

    def test_the_database_test_says_how_it_answered(self):
        # ADM-448: the server's own, and a typed one that answers nothing.
        with Place() as place:
            csrf = place.sign_in()
            r = place.client.post("/opendmtq/admin/server/settings/db/test", data={"csrf": csrf}, follow_redirects=True)
            self.assertRegex(r.get_data(as_text=True), r"The database answered in \d+ ms: SQLite [\d.]+, [\d.]+ KB\.")
            r = place.client.post("/opendmtq/admin/server/settings/db/test", follow_redirects=True,
                                  data={"csrf": csrf, "which": "move", "kind": "pgsql", "host": "127.0.0.1", "port": "9",
                                        "name": "odq", "user": "odq"})
            self.assertIn("The database cannot be used: nothing answers at 127.0.0.1:9", r.get_data(as_text=True))

    def test_the_command_line_changes_it_on_docker_and_kubernetes(self):
        # ADM-449: no Change, Move or Use there: the commands, and the forms refused with them.
        with Place("docker") as place:
            csrf = place.sign_in()
            html = place.page()
            self.assertIn("./opendmtq db move &lt;address&gt;", html)
            self.assertIn("./opendmtq cache use redis://&lt;address&gt;:6379/0", html)
            self.assertNotIn('id="db-move-form"', html)
            r = place.client.post("/opendmtq/admin/server/settings/db/move", data={"csrf": csrf, "url": "sqlite:/x.db3"},
                                  follow_redirects=True)
            self.assertIn("This server's database is set in .env. To move it, run on the server PC:", r.get_data(as_text=True))
        with Place("kubernetes") as place:
            place.sign_in()
            html = place.page()
            self.assertIn("database.driver=", html)
            # The way that keeps the data (docs/kubernetes.md): a backup, the upgrade, the restore of that backup (before:
            # the upgrade alone, which starts the release on an empty database).
            sheet = html[html.index('<dialog class="sheet" id="sheet-db"'):html.index('<dialog class="sheet" id="sheet-cache"')]
            self.assertRegex(sheet, r'<ol class="happens">\s*<li><a href="/opendmtq/admin/backups">Back up now, on the Backups '
                                    r'page\.</a></li>\s*<li>Change the release\'s database:.*?helm upgrade.*?</li>\s*<li>Restore '
                                    r'that backup, on the Backups page of the release on its new database\.</li>')
            self.assertIn("Set by the Helm chart's values", html)

    def test_change_writes_env_with_the_password_in_a_file_and_restarts(self):
        # ADM-450: the same database reached another way: tested, .env written (DATABASE_URL with the new options, the
        # password in data/secrets that DATABASE_PASSWORD_FILE names, never in .env), the restart asked for.
        # A documentation address (192.0.2.0/24, never anyone's), which only the Settings card is told of: the pages' own
        # handle stays on the test's file (they reach the database DATABASE_URL names since 0.12.0).
        with Place(env={"DATABASE_URL": "postgres://odq@192.0.2.20:5432/odq", "DATABASE_PASSWORD": "old"}) as place, \
                own_handle(place), mock.patch.dict(os.environ, {"OPENDMTQ_ROOT": place.root}):
            place.write(".env", place.read(".env") + "DATABASE_URL=postgres://odq@192.0.2.20:5432/odq\nDATABASE_PASSWORD=old\n")
            csrf = place.sign_in()
            answered = {"ok": True, "words": "answered", "dialect": "pgsql", "has_data": True}
            with mock.patch.object(database_card, "look", return_value={"state": "ok", "dialect": "pgsql", "timeouts": [5, 5, 30]}), \
                    mock.patch.object(database_card, "test", return_value=answered), \
                    mock.patch.object(database_card, "RESTART_AFTER", 0.01):
                r = place.client.post("/opendmtq/admin/server/settings/db/change", data={
                    "csrf": csrf, "password": "n3w pass", "tls": "verify", "ca_path": "", "cert_path": "", "key_path": "",
                    "connect_timeout": "9", "lock_timeout": "5", "statement_timeout": "30", "persistent": "yes"})
                self.assertEqual(r.status_code, 200)
                self.assertIn("restart-wait", r.get_data(as_text=True))
                time.sleep(0.3)
            env = place.env_file()
            self.assertEqual(env["DATABASE_URL"], "postgres://odq@192.0.2.20:5432/odq?tls=verify&connect_timeout=9")
            self.assertEqual(env["DATABASE_PASSWORD"], "")
            self.assertEqual(env["DATABASE_PERSISTENT"], "yes")
            # Named from the install's folder, which a host install's admin service knows (OPENDMTQ_ROOT): data/ and .env
            # taken to another folder keep naming it (DB-174; before, this folder's absolute path).
            self.assertRegex(env["DATABASE_PASSWORD_FILE"], r"^data/secrets/database-password-[0-9a-f]{12}$")
            with open(place.path(env["DATABASE_PASSWORD_FILE"]), encoding="utf-8") as f:
                self.assertEqual(f.read(), "n3w pass\n")
            self.assertNotIn("n3w pass", place.read(".env"))
            self.assertTrue(os.path.exists(place.path("run/restart.request")))
            # What the change did is said on the first look at the Server page after the restart, once (the waiting page
            # does not take it).
            after = place.page()
            # Named as its tile names it (ADM-538).
            self.assertIn("The server reaches the PostgreSQL database odq on 192.0.2.20 with the new settings.", after)
            self.assertNotIn("with the new settings.", place.page())
            # Settings with which the database does not answer: nothing changes, and the page says why.
            os.remove(place.path("run/restart.request"))
            before = place.read(".env")
            refused = {"ok": False, "why": "login", "detail": "", "words": "did not answer", "dialect": "pgsql"}
            with mock.patch.object(database_card, "test", return_value=refused):
                r = place.client.post("/opendmtq/admin/server/settings/db/change", follow_redirects=True,
                                      data={"csrf": csrf, "tls": "off", "ca_path": "", "cert_path": "", "key_path": ""})
            self.assertIn("Nothing changed: with these settings the database cannot be used: the user or the password is not right",
                          r.get_data(as_text=True))
            self.assertEqual(place.read(".env"), before)
            time.sleep(0.1)
            self.assertFalse(os.path.exists(place.path("run/restart.request")))


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class TestWords(unittest.TestCase):
    """ADM-480: another database's Test in the page's words, in both languages: a server's version by its numbers (as
    MariaDB 10.11 and 12.3, MySQL 8.4 and PostgreSQL 19 from Debian's packages named themselves to the drivers); a
    database that holds no data said to be empty, not 0 B or the megabytes of PostgreSQL's own catalogue; MySQL's and
    MariaDB's 1044 and 1045 said as what they may be (DB-152, DB-153)."""

    VERSIONS = (("5.5.5-10.11.19-MariaDB-ubu2204-log", "mariadb", "MariaDB 10.11.19"),
                ("12.3.3-MariaDB-ubu2404-log", "mariadb", "MariaDB 12.3.3"),
                ("8.4.13", "mysql", "MySQL 8.4.13"),
                ("19.0 (Debian 19.0-2.pgdg13+1)", "pgsql", "PostgreSQL 19.0"))

    def said(self, lang, answer, size):
        """test()'s words for another database whose check gives answer and whose size is size."""
        target = data_settings.parse("mariadb://odq@192.168.1.20:3306/opendmtq")
        handle = mock.Mock(size=mock.Mock(return_value=size))
        with admin.app.test_request_context(headers={"Cookie": f"opendmtq_lang={lang}"}), \
                mock.patch.object(database_card.data_move, "check_target", return_value=dict(answer)), \
                mock.patch.object(dbm.Database, "connect", return_value=handle):
            return str(database_card.test(target)["words"])

    def test_a_database_named_in_sentences_as_its_tile_names_it(self):
        # ADM-538: in the pages' sentences (where the data is now, what stays, why a move stopped) a database is named by
        # its kind, its own name and its server, the server's own file as the file on the server PC: never its address's
        # scheme, user and default port, nor the file's whole path (before: "mariadb://opendmtq@192.168.1.20:3306/odq",
        # "/home/.../data/state/dmtq.db3").
        with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=en"}):
            self.assertEqual(database_card.named(data_settings.parse("mariadb://odq@192.168.1.20:3306/odq_other")),
                             "the MariaDB database odq_other on 192.168.1.20")
            self.assertEqual(database_card.named(data_settings.parse("postgres://odq@db.example:6543/opendmtq")),
                             "the PostgreSQL database opendmtq on db.example:6543")
            self.assertEqual(database_card.named(data_settings.DbSettings("sqlite", path=database_card.default_sqlite())),
                             "the file on the server PC")
            self.assertEqual(database_card.named(data_settings.DbSettings("sqlite", path="/srv/other.db3")),
                             "the file /srv/other.db3 on the server PC")
            # A move's record names them alike, and one from before these names by its address as it was kept.
            record = {"to_d": database_card.place_of(data_settings.parse("mariadb://odq@192.168.1.20:3306/odq_other")),
                      "from_d": database_card.place_of(data_settings.DbSettings("sqlite", path=database_card.default_sqlite())),
                      "to": "mariadb://odq@192.168.1.20:3306/odq_other", "from": database_card.default_sqlite()}
            with mock.patch.object(database_card, "move_record", return_value=(record, "{}")), \
                    mock.patch.object(database_card, "mark_record", return_value=True), \
                    mock.patch.object(database_card, "changed"):
                said = database_card.landing()
            self.assertEqual(said, ["The server now keeps its data in the MariaDB database odq_other on 192.168.1.20. The data "
                                    "in the file on the server PC stays as it was."])
            self.assertEqual(database_card.named("mariadb://odq@192.168.1.20:3306/odq"), "mariadb://odq@192.168.1.20:3306/odq")
        with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=ko"}):
            with mock.patch.object(database_card, "move_record", return_value=(record, "{}")), \
                    mock.patch.object(database_card, "mark_record", return_value=True), \
                    mock.patch.object(database_card, "changed"):
                said = database_card.landing()
            self.assertEqual(said, ["이제 서버의 데이터는 192.168.1.20의 MariaDB 데이터베이스 odq_other에 있습니다. 서버 PC의 파일에 "
                                    "있던 데이터는 그대로 남아 있습니다."])

    def test_the_certificates_step_is_offered_after_a_stop_at_them_alone(self):
        # ADM-540: the check's list marks the item it stopped at with certs only for encryption and certificate reasons
        # (its page then offers Give certificates): never for no answer, a wrong password or a database in use (before:
        # offered beside every failed check).
        look = database_card.described(data_settings.parse("mariadb://odq@192.168.1.20:3306/odq"))
        with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=en"}):
            for why, offered in (("refused", False), ("login", False), ("in_use", False), ("timeout", False),
                                 ("certificate", True), ("tls_needed", True), ("client_cert_needed", True), ("login_cert", True)):
                items = database_card.checklist({"ok": False, "why": why, "detail": ""}, look)
                self.assertEqual(any(it["certs"] for it in items), offered, (why, items))

    def test_versions_by_their_numbers_and_no_data_as_empty(self):
        for raw, dialect, shown in self.VERSIONS:
            answer = {"ok": True, "dialect": dialect, "version": raw, "ms": 141, "has_data": False}
            self.assertEqual(self.said("en", answer, 8_065_024), f"The database answered in 141 ms: {shown}, empty.")
            self.assertEqual(self.said("ko", answer, 0), f"데이터베이스가 141ms 만에 응답했습니다: {shown}, 비어 있음.")
            # The check's version item names it alike.
            with admin.app.test_request_context():
                items = database_card.checklist(answer, {"dialect": dialect, "user": "odq"})
            self.assertEqual(items[3]["note"] if dialect != "sqlite" else "", shown)
        # One that holds data: its size.
        answer = {"ok": True, "dialect": "mariadb", "version": "12.3.3-MariaDB-ubu2404-log", "ms": 9, "has_data": True}
        self.assertEqual(self.said("en", answer, 3 * 1024 * 1024), "The database answered in 9 ms: MariaDB 12.3.3, 3 MB.")
        # ADM-495: this server's own data there (the database it runs on, which the Change form tests, or an earlier copy
        # of it) is no other server's and no empty database either: its size (before: "empty").
        answer = {"ok": True, "dialect": "mariadb", "version": "12.3.3-MariaDB-ubu2404-log", "ms": 9, "has_data": False,
                  "own": True}
        self.assertEqual(self.said("en", answer, 3 * 1024 * 1024), "The database answered in 9 ms: MariaDB 12.3.3, 3 MB.")
        self.assertEqual(self.said("ko", answer, 3 * 1024 * 1024), "데이터베이스가 9ms 만에 응답했습니다: MariaDB 12.3.3, 3 MB.")

    def test_an_address_that_names_nothing_in_the_pages_words(self):
        # ADM-490: what the address parser refuses (fields left empty, a whole address of another kind, a port that is no
        # number, an option it does not know) in the page's words, both languages, never naming DATABASE_URL (before: the
        # parser's English sentence, "DATABASE_URL names no address of the database server", on the Korean page too).
        cases = (({"kind": "mysql", "host": "", "name": "opendmtq"}, "no address of the database server is given",
                  "데이터베이스 서버의 주소가 없습니다"),
                 ({"url": "oracle://opendmtq@192.168.1.20/opendmtq"},
                  "the whole address starts with none of mysql://, mariadb://, postgres:// and sqlite:",
                  "전체 주소가 mysql://, mariadb://, postgres://, sqlite: 중 어느 것으로도 시작하지 않습니다"),
                 ({"url": "mariadb://opendmtq@192.168.1.20:99999/opendmtq"}, "the port is no number from 1 to 65535: 99999",
                  "포트가 1에서 65535 사이의 숫자가 아닙니다: 99999"),
                 ({"url": "mariadb://opendmtq@192.168.1.20/opendmtq?colour=red"},
                  "the whole address has an option this server does not know: colour",
                  "전체 주소에 이 서버가 모르는 옵션이 있습니다: colour"),
                 ({"kind": "pgsql", "host": "192.168.1.20", "name": ""}, "no database name is given",
                  "데이터베이스 이름이 없습니다"))
        for form, en, ko in cases:
            for lang, words in (("en", en), ("ko", ko)):
                with admin.app.test_request_context(headers={"Cookie": f"opendmtq_lang={lang}"}):
                    with self.assertRaises(admin.core.Refused) as caught:
                        database_card.target_from_form(form, None)
                    said = str(caught.exception.words)
                self.assertEqual(said, words, form)
                self.assertNotIn("DATABASE_URL", said)

    def test_one_play_and_one_player(self):
        # ADM-492: plays and players counted, one and more, wherever the card says them (the tile, the details' size, the
        # check of another server's data, the words after taking it): "1 play, 1 player" (before: "1 plays, 1 players").
        for lang, one, many in (("en", "1 play, 1 player", "1,200 plays, 2 players"),
                                ("ko", "플레이 1회, 플레이어 1명", "플레이 1,200회, 플레이어 2명")):
            with admin.app.test_request_context(headers={"Cookie": f"opendmtq_lang={lang}"}):
                self.assertEqual(database_card.tile({"dialect": "sqlite", "size": 4096, "plays": 1, "players": 1})["facts"],
                                 [one])
                self.assertEqual(database_card.tile({"dialect": "sqlite", "size": 4096, "plays": 1200, "players": 2})["facts"],
                                 [many])
                self.assertTrue(str(database_card.holds_words({"players": 1, "plays": 1})).endswith(
                    "1 player, 1 play" if lang == "en" else "플레이어 1명, 플레이 1회"))

    def test_what_mysql_does_not_say_apart(self):
        where = {"name": "opendmtq_none"}
        for lang, no_access, login_cert in (
                ("en", "there is no database named opendmtq_none, or the account may not use it",
                 "the user or the password is not right, or the account signs in with a client certificate only"),
                ("ko", "이름이 opendmtq_none인 데이터베이스가 없거나, 이 계정이 쓸 수 없습니다",
                 "사용자 이름이나 비밀번호가 맞지 않거나, 클라이언트 인증서로만 로그인하는 계정입니다")):
            with admin.app.test_request_context(headers={"Cookie": f"opendmtq_lang={lang}"}):
                self.assertEqual(str(database_card.why_words("no_access", "", where)), no_access)
                self.assertEqual(str(database_card.why_words("login_cert", "", where)), login_cert)
                # Both stop the check at its sign-in.
                for why in ("no_access", "login_cert"):
                    items = database_card.checklist({"ok": False, "why": why, "dialect": "mariadb"},
                                                    {"dialect": "mariadb", "name": "opendmtq_none"})
                    self.assertEqual([i["state"] for i in items], ["ok", "ok", "bad", "skip", "skip"], why)


def move_job(place, csrf, target, wait=True, **form):
    """A move to target (a SQLite file) through the Move form, its job's id; waited for to its end with wait."""
    r = place.client.post("/opendmtq/admin/server/settings/db/move",
                          data=dict({"csrf": csrf, "kind": "sqlite", "file": target}, **form))
    assert r.status_code == 302, (r.status_code, r.get_data(as_text=True)[:400])
    job = r.headers["Location"].split("job=")[1]
    for _ in range(600 if wait else 0):
        if admin.jobs._jobs[job]["state"] != "running":
            break
        time.sleep(0.05)
    return job


@unittest.skipUnless(HAVE_FLASK and PHP, "needs Flask and PHP's command line (the tools image with the server's runner)")
class MoveOnSqlite(unittest.TestCase):
    """ADM-451, ADM-452, ADM-481, ADM-482: a move to another SQLite file through the page, end to end: the target prepared
    by setup-db.php, every row copied and compared, .env and the restart, the source's writes held from the last copy
    to the restart, and on the new database the maintenance notice ended at the admin service's start, the landing's
    words once."""

    def test_move_and_landing(self):
        with Place() as place:
            # Something to move: a player and an account.
            db = dbm.Database.connect(data_settings.parse("sqlite:" + place.db), "test")
            try:
                db.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (1, '민호', '1', 'device-1')")
                db.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', '{\"text\": \"hi\"}', 1)")
            finally:
                db.close()
            csrf = place.sign_in()
            # An API token of the owner's, made before the move, for the API's answer while the writes are held.
            held_token = place.token()
            target = place.path("data/elsewhere/moved.db3")
            os.makedirs(os.path.dirname(target))
            with mock.patch.object(database_card, "RESTART_AFTER", 0.01), mock.patch.object(database_card, "HOLD_LIMIT", 3, create=True):
                job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "done", said["log"])
                time.sleep(0.2)
                # ADM-481: from the last copy to the restart, the file the server leaves takes no write: this process's
                # own are refused at once (a page says the database cannot be written now), the game server's wait and
                # are refused past their wait; nothing written then is lost on the way to the new database. Before: an
                # account made 2 s after the move went into the old file.
                started = time.monotonic()
                with self.assertRaises(dbm.DbError) as caught:
                    with admin.core.db() as con:
                        con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES "
                                    "('late', 'x', '', 0, 1, 0)")
                self.assertEqual(caught.exception.kind, "moved")
                self.assertLess(time.monotonic() - started, 1)
                r = place.client.post("/opendmtq/admin/setup/player", data={"csrf": csrf, "name": "tester"},
                                      headers={"Referer": "http://localhost/opendmtq/admin/setup?step=players"})
                self.assertEqual(r.status_code, 503)
                # Said as what it is: never "missing or damaged", which would send an owner to a backup.
                held_page = r.get_data(as_text=True)
                self.assertIn(html.escape(place_words("en", "db.moving_now")), held_page)
                self.assertNotIn("damaged", held_page)
                # ADM-539: not saved, said so; the restart's wait follows the server and then goes back to the form's page,
                # to send it again there; no way to the backups from here (before: a still page with Status and Backups).
                self.assertIn("was not saved", held_page)
                self.assertIn(f'id="restart-wait" data-ping="/opendmtq/admin/setup/ping" data-instance="{admin_setup.STARTED}" '
                              'data-back="/opendmtq/admin/setup?step=players"', held_page)
                self.assertNotIn("/opendmtq/admin/backups", held_page[held_page.index("<main"):])
                # The API's answer the same refusal, in its own words.
                api = place.client.post("/opendmtq/api/v1/accounts", json={"name": "late3"},
                                        headers={"Authorization": "Bearer " + held_token})
                self.assertEqual((api.status_code, api.get_json()["error"]["code"]), (503, "database_moving"))
                self.assertIn("Not saved", api.get_json()["error"]["message"])
                other = sqlite3.connect(place.db, timeout=0.3)
                try:
                    with self.assertRaises(sqlite3.OperationalError):
                        other.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES "
                                      "('late2', 'x', '', 0, 1, 0)")
                        other.commit()
                finally:
                    other.close()
                self.assertEqual(rows_of(place.db, "SELECT COUNT(*) FROM SiteUser WHERE name IN ('late', 'tester', 'late2')"),
                                 [(0,)])
                # A restart that never comes: the writes taken again after the hold's limit.
                time.sleep(3.5)
                with admin.core.db() as con:
                    con.execute("DELETE FROM ServerState WHERE name = 'never'")

            log = "\n".join(said["log"])
            for step in ("Testing the new database", "Checking this server's data", "Maintenance on", "Preparing the new database",
                         "Copying", "Comparing the two databases", "Switching to the new database and restarting"):
                self.assertIn(step, log)
            # Each stage once (ADM-534; before, the switch's line came twice, its stage's and the job's end's).
            self.assertEqual(log.count("Switching to the new database and restarting"), 1, log)
            # The rows there, the move's record beside them, .env and the restart.
            self.assertEqual(rows_of(target, "SELECT nickname FROM Member"), [("민호",)])
            record = json.loads(rows_of(target, "SELECT value FROM ServerState WHERE name = 'db_move'")[0][0])
            self.assertEqual((record["from"], record["to"], record["said"], record["ended"]), (place.db, target, False, False))
            self.assertEqual(place.env_file()["DATABASE_URL"], "sqlite:" + target)
            self.assertTrue(os.path.exists(place.path("run/restart.request")))
            self.assertTrue(admin.songs.maintenance()[0])
            # The source as it was (nothing written there by the move).
            self.assertEqual(rows_of(place.db, "SELECT COUNT(*) FROM ServerState WHERE name = 'db_move'"), [(0,)])
            with mock.patch.dict(os.environ, {"DATABASE_URL": "sqlite:" + target}):
                # ADM-482: the admin service started on the new file ends the maintenance notice the move put on at its
                # start (core.at_start), before anyone looks at a page: the game takes songs' starts again. Before: only
                # a look at the Server page or the setup's address step ended it (through the API alone, never).
                with mock.patch.object(admin.core, "_start_work", [database_card.after_move]):
                    admin.core.run_start_work()
                self.assertFalse(admin.songs.maintenance()[0])
                record = json.loads(rows_of(target, "SELECT value FROM ServerState WHERE name = 'db_move'")[0][0])
                self.assertEqual((record["ended"], record["said"]), (True, False))
                # The start on it in the new database's record of changes.
                self.assertEqual(rows_of(target, "SELECT COUNT(*) FROM AuditLog WHERE what = 'server_settings:database-moved'"),
                                 [(1,)])
                # ADM-452: its page says where the data is, once.
                first = place.page()
                # Each named as the tiles name them (ADM-538): another file by its path, the server's own as the file on
                # the server PC.
                self.assertIn(f"The server now keeps its data in the file {target} on the server PC. The data in the file "
                              "on the server PC stays as it was.", first)
                self.assertNotIn("now keeps its data", place.page())
            self.assertFalse(admin.songs.maintenance()[0])

    def test_a_server_with_no_players_moves_without_maintenance(self):
        # ADM-483: a server no player could start a song on (a new one, the first setup's move) puts no maintenance
        # notice on, says no such stage in its log or its sheet. Before: "Maintenance on: players cannot start a song".
        with Place() as place:
            csrf = place.sign_in()
            target = place.path("data/elsewhere/new.db3")
            os.makedirs(os.path.dirname(target))
            maintained = []
            real = admin.song_pages.set_notice
            with mock.patch.object(database_card, "RESTART_AFTER", 0.01), mock.patch.object(database_card, "HOLD_LIMIT", 0.5, create=True), \
                    mock.patch.object(admin.song_pages, "set_notice", lambda on, m: maintained.append(on) or real(on, m)):
                job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "done", said["log"])
                self.assertNotIn("Maintenance", "\n".join(said["log"]))
                self.assertEqual(maintained, [])
                self.assertEqual(said["stages"], ["db.step_test", "db.step_check", "db.step_prepare", "db.step_copy",
                                                  "db.step_compare", "db.step_switch"])
                for lang in ("en", "ko"):
                    place.client.set_cookie("opendmtq_lang", lang, path="/")
                    with mock.patch.object(admin.jobs, "nothing_to_follow", lambda job_id: False):
                        page = place.client.get(f"/opendmtq/admin/server?job={job}").get_data(as_text=True)
                    stages = page[page.index('<ol class="moving"'):]
                    stages = stages[:stages.index("</ol>")]
                    self.assertEqual(len(re.findall(r'<li data-line="', stages)), 6)
                    self.assertNotIn(place_words(lang, "db.step_quiet").split(":")[0], stages)
                time.sleep(0.6)

    def test_a_stop_after_the_last_copy_lets_everything_go(self):
        # ADM-493: a move that stops after its last copy (.env not written: a read-only folder), with players there and
        # so the maintenance notice on: the source's writes taken again at once, the notice ended, why in words.
        with Place() as place:
            db = dbm.Database.connect(data_settings.parse("sqlite:" + place.db), "test")
            try:
                db.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (1, 'Mina', '1', 'device-1')")
            finally:
                db.close()
            csrf = place.sign_in()
            target = place.path("data/elsewhere/stopped.db3")
            os.makedirs(os.path.dirname(target))
            refused = OSError(30, "Read-only file system", "/srv/opendmtq/.env")
            with mock.patch.object(database_card, "write_env", side_effect=refused), \
                    mock.patch.object(database_card, "HOLD_LIMIT", 120, create=True):
                job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "failed", said["log"])
                self.assertIn("The move stopped: /srv/opendmtq/.env could not be written.",
                              "\n".join(str(w) for _, w in said["said"]))
                # Nothing held any more: the notice the move put on is off, and a write goes through at once.
                self.assertFalse(admin.songs.maintenance()[0])
                started = time.monotonic()
                with admin.core.db() as con:
                    con.execute("DELETE FROM ServerState WHERE name = 'never'")
                self.assertLess(time.monotonic() - started, 2)
                self.assertFalse(os.path.exists(place.path("run/restart.request")))

    def test_rows_written_during_the_copy_are_copied_again(self):
        # ADM-494: a row the game writes while the first copy is made (after its snapshot, before the writes are held) is
        # found by the look under the hold and its table copied again, the writes still held: the row is in the new
        # database, and nothing waits on a hold left behind.
        with Place() as place:
            db = dbm.Database.connect(data_settings.parse("sqlite:" + place.db), "test")
            try:
                db.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (1, 'Mina', '1', 'device-1')")
            finally:
                db.close()
            csrf = place.sign_in()
            target = place.path("data/elsewhere/again.db3")
            os.makedirs(os.path.dirname(target))
            real = database_card.data_move.snapshot
            calls = []

            def snapshot(source, path, **kw):
                out = real(source, path, **kw)
                calls.append(path)
                if len(calls) == 1:
                    # The game's own write, after the first snapshot: another connection to the file.
                    other = sqlite3.connect(place.db, timeout=5)
                    other.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (2, 'Late', '2', 'device-2')")
                    other.commit()
                    other.close()
                return out

            with mock.patch.object(database_card.data_move, "snapshot", snapshot), \
                    mock.patch.object(database_card, "RESTART_AFTER", 0.01), \
                    mock.patch.object(database_card, "HOLD_LIMIT", 1, create=True):
                job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "done", said["log"])
            self.assertIn("Rows changed during the copy: copying them again", said["log"])
            self.assertEqual(len(calls), 2)
            self.assertEqual(rows_of(target, "SELECT nickname FROM Member ORDER BY id"), [("Mina",), ("Late",)])
            time.sleep(1.2)

    def test_a_move_goes_through_while_something_writes_all_the_time(self):
        # ADM-533: the game writes a row at every snapshot the move takes (a server written to every few seconds): the
        # first copy, then the writes held, the changed table alone copied again under the hold, done; what the game wrote
        # after the hold was refused, never lost (before: each round let the writes go and copied every table again, and
        # the move stopped after three: "after the copy the two databases do not hold the same").
        with Place() as place:
            db = dbm.Database.connect(data_settings.parse("sqlite:" + place.db), "test")
            try:
                db.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (1, 'Mina', '1', 'device-1')")
            finally:
                db.close()
            csrf = place.sign_in()
            target = place.path("data/elsewhere/busy.db3")
            os.makedirs(os.path.dirname(target))
            real = database_card.data_move.snapshot
            calls, written = [], []

            def snapshot(source, path, **kw):
                out = real(source, path, **kw)
                calls.append(kw.get("tables"))
                # The game's own write after each snapshot: another connection, which a hold makes wait and refuses.
                n = len(calls) + 1
                other = sqlite3.connect(place.db, timeout=0.5)
                try:
                    other.execute("INSERT INTO Member (id, nickname, guid, udid) VALUES (?, ?, ?, ?)",
                                  (n, f"Late {n}", str(n), f"device-{n}"))
                    other.commit()
                    written.append(n)
                except sqlite3.OperationalError:
                    pass
                finally:
                    other.close()
                return out

            with mock.patch.object(database_card.data_move, "snapshot", snapshot), \
                    mock.patch.object(database_card, "RESTART_AFTER", 0.01), \
                    mock.patch.object(database_card, "HOLD_LIMIT", 1, create=True):
                job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "done", said["log"])
            # The first snapshot every table, the second the changed ones alone (the players' table, and the rankings'
            # change number that follows it).
            self.assertEqual((len(calls), calls[0]), (2, None))
            self.assertIn("Member", calls[1])
            self.assertNotIn("PlayLog", calls[1])
            self.assertEqual(said["log"].count("Rows changed during the copy: copying them again"), 1)
            # The row written before the hold is in the new database; the one tried under it was refused.
            self.assertEqual(written, [2])
            self.assertEqual(rows_of(target, "SELECT nickname FROM Member ORDER BY id"), [("Mina",), ("Late 2",)])
            time.sleep(1.2)

    def test_a_stop_says_why_in_words(self):
        # ADM-484: a move that stops on a file this PC refused, on a statement a database refused: why in the page's
        # words, in both languages, the system's own text in the log alone. Before: "응답: [Errno 30] Read-only file
        # system: ..." on the Korean page.
        refused = OSError(30, "Read-only file system", "/srv/opendmtq/data/backups/.moving-1/snapshot-0.db3")
        for lang, words in (("en", "The move stopped: /srv/opendmtq/data/backups/.moving-1/snapshot-0.db3 could not be "
                                   "written. Nothing changed"),
                            ("ko", "옮기기를 멈췄습니다: /srv/opendmtq/data/backups/.moving-1/snapshot-0.db3 파일을 쓸 수 "
                                   "없습니다. 바뀐 것은 없으며")):
            with Place() as place:
                csrf = place.sign_in()
                place.client.set_cookie("opendmtq_lang", lang, path="/")
                target = place.path("data/elsewhere/new.db3")
                os.makedirs(os.path.dirname(target))
                with mock.patch.object(database_card.data_move, "snapshot", side_effect=refused):
                    job = move_job(place, csrf, target)
                said = admin.jobs._jobs[job]
                self.assertEqual(said["state"], "failed")
                text = "\n".join(str(w) for _, w in said["said"])
                self.assertIn(words, text)
                for raw in ("Errno", "Read-only file system", "it answered", "응답:"):
                    self.assertNotIn(raw, text)
                # The server goes on where it was: its writes taken again at once.
                with admin.core.db() as con:
                    con.execute("DELETE FROM ServerState WHERE name = 'never'")

    def test_a_move_is_followed_in_its_sheet(self):
        # ADM-467: a move under way is followed in the Database sheet, which opens at its stages (the page has no card of
        # its own for it at its top): each stage its log names, in the job's language, the log, and the restart's wait
        # once it is done. Before: a log box at the page's top.
        with Place() as place:
            place.sign_in()
            going = threading.Event()
            with admin.app.test_request_context():
                job = admin.jobs.start_page_task("db-move", lambda say: (going.wait(10) and [], True))
            try:
                for lang, copying in (("en", "Copying {n} rows"), ("ko", "행 {n}개를 복사합니다")):
                    place.client.set_cookie("opendmtq_lang", lang, path="/")
                    page = place.client.get(f"/opendmtq/admin/server?job={job}").get_data(as_text=True)
                    sheet = page[page.index('<dialog class="sheet" id="sheet-db"'):]
                    self.assertIn('data-open-at="moving"', sheet[:200])
                    stages = sheet[sheet.index('<ol class="moving"'):]
                    self.assertEqual(len(re.findall(r'<li data-line="', stages[:stages.index("</ol>")])), 7)
                    self.assertIn(f'data-line="{copying}"', sheet)
                    self.assertIn(f'data-job="/opendmtq/admin/jobs/{job}"', sheet)
                    self.assertIn("/opendmtq/admin/server/restarting?instance=", sheet)
                    self.assertNotIn('<section class="card" aria-live="polite">', page)
            finally:
                going.set()


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class CacheAndHttps(unittest.TestCase):
    """ADM-453, ADM-454: the Cache group with no cache; the HTTPS group on each install."""

    def test_no_cache(self):
        with Place() as place:
            csrf = place.sign_in()
            r = place.client.post("/opendmtq/admin/server/settings/cache/empty", data={"csrf": csrf}, follow_redirects=True)
            self.assertIn("Not used", r.get_data(as_text=True))
            # A store that answers nothing: Use refused, .env untouched.
            r = place.client.post("/opendmtq/admin/server/settings/cache/use", follow_redirects=True,
                                  data={"csrf": csrf, "host": "127.0.0.1", "port": "9", "db": "0", "tls": "off"})
            self.assertIn("Nothing changed: the cache did not answer:", r.get_data(as_text=True))
            self.assertNotIn("CACHE_URL", place.read(".env"))

    def test_a_change_of_the_same_store_keeps_its_password(self):
        # ADM-458: the same store reached another way (a new prefix) with no password typed: tested with the password set
        # now, which .env keeps naming; another store gets none it was not given.
        env = {"CACHE_URL": "redis://cache.example.test:6379/0", "CACHE_PASSWORD_FILE": ""}
        with Place(env=env) as place:
            with open(place.path("data/cache-password"), "w", encoding="utf-8") as f:
                f.write("kept-pass\n")
            env_file = f"CACHE_URL=redis://cache.example.test:6379/0\nCACHE_PASSWORD_FILE={place.path('data/cache-password')}\n"
            place.write(".env", place.read(".env") + env_file)
            csrf = place.sign_in()
            tested = []
            answered = lambda s: tested.append(s) or {"ok": True, "words": "answered"}
            with mock.patch.dict(os.environ, {"CACHE_PASSWORD_FILE": place.path("data/cache-password")}), \
                    mock.patch.object(cache_card, "test", answered), \
                    mock.patch.object(database_card, "restart_soon", lambda after=None: None):
                r = place.client.post("/opendmtq/admin/server/settings/cache/use", data={
                    "csrf": csrf, "which": "use", "host": "cache.example.test", "port": "6379", "db": "0", "prefix": "odq2:",
                    "tls": "off", "password": "", "ca_path": "", "cert_path": "", "key_path": ""})
                self.assertIn("restart-wait", r.get_data(as_text=True))
                self.assertEqual(tested[-1].password, "kept-pass")
                # The flow's check of the same store with no password typed tries it with the one set now too, as its Use
                # will (before: without, and the check stopped at signing in).
                place.client.post("/opendmtq/admin/server/settings/cache/test", data={
                    "csrf": csrf, "which": "use", "step": "check", "host": "cache.example.test", "port": "6379", "db": "0",
                    "prefix": "odq2:", "tls": "off", "password": "", "ca_path": "", "cert_path": "", "key_path": ""})
                self.assertEqual(tested[-1].password, "kept-pass")
                after = place.env_file()
                self.assertEqual(after["CACHE_URL"], "redis://cache.example.test:6379/0?prefix=odq2:")
                self.assertEqual(after["CACHE_PASSWORD_FILE"], place.path("data/cache-password"))
                # Another store: no password of the old one's.
                r = place.client.post("/opendmtq/admin/server/settings/cache/use", data={
                    "csrf": csrf, "which": "use", "host": "other.example.test", "port": "6379", "db": "0", "tls": "off",
                    "password": "", "ca_path": "", "cert_path": "", "key_path": ""})
                self.assertEqual(tested[-1].password, "")
                self.assertEqual(place.env_file()["CACHE_PASSWORD_FILE"], "")

    def test_https_on_each_install(self):
        with Place("host"):
            self.assertEqual(https_card.look()["state"], "host")
        with Place("kubernetes"):
            self.assertEqual(https_card.look()["state"], "helm")
        with Place("docker") as place:
            # ADM-464: before the first up (no authority made yet) the command line's words: no certificate yet, the
            # command that makes the server's own; plain HTTP where the edge says it has none it can use.
            self.assertEqual(https_card.look()["state"], "none")
            with admin.app.test_request_context():
                v = https_card.view()
            self.assertEqual((str(v["state"]), v["lamp"], v["can_check"]),
                             ("Off: no certificate yet (./opendmtq up makes the server's own)", "wait", True))
            with admin.app.test_request_context(headers={"Cookie": "opendmtq_lang=ko"}):
                self.assertEqual(str(https_card.view()["state"]), "꺼짐: 아직 인증서가 없습니다(./opendmtq up이 이 서버의 인증서를 만듭니다)")
            place.write("https/edge-plain", "")
            self.assertEqual(https_card.look()["state"], "plain")
            os.remove(place.path("https/edge-plain"))
            if OPENSSL:
                certificates(place.path("https"))
                shutil.copy(place.path("https/ca.pem"), place.path("https/ca.crt"))
                look = https_card.look()
                self.assertEqual((look["state"], look["authority"], look["certificate"]["subject"]),
                                 ("own", "own", "CN=Settings Test CA, O=OpenDMTQ tests"))
            # The edge answering with the owner's certificate, as its check described it (edge-owner).
            ends = int(time.time()) + 10 * 86400
            place.write("https/edge-owner", json.dumps({"ok": True, "subject": "CN=play.example.test", "issuer": "CN=Owner CA",
                                                         "names": ["DNS:play.example.test", "IP Address:192.168.1.10"],
                                                         "fingerprint": "AB:CD", "begins": 1, "ends": ends,
                                                         "authority": "owner", "chain": 2}))
            with admin.app.test_request_context():
                v = https_card.view()
            self.assertEqual((v["look"]["state"], v["lamp"]), ("owner", "wait"))
            # ADM-464: its names as the command line shows them, without check.php's DNS: and IP Address:.
            self.assertEqual(v["look"]["certificate"]["names"], ["play.example.test", "192.168.1.10"])
            # ADM-468: its fingerprint on the card and in the rows breaks only after a colon.
            self.assertEqual(str(v["card"]["fingerprint_words"]), '<span class="fp">SHA-256 AB:<wbr>CD</span>')
            self.assertIn('<span class="fp">SHA-256 AB:<wbr>CD</span>', [str(r["value"]) for r in v["rows"]])
            self.assertIn({"label": "Names", "value": "play.example.test, 192.168.1.10", "note": ""}, v["rows"])
            self.assertIn("which ends on", str(v["state"]))
            self.assertIn("./opendmtq https use <chain.pem> <key.pem> [--ca <ca.pem>]", v["commands"])


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class Routes(unittest.TestCase):
    """API-340 to API-349: the Settings card's routes, each answering and refused as the table says."""

    def test_settings(self):
        with Place(env={"LOG_FORMAT": "json"}) as place:
            token, reader = place.token("write"), place.token("read")
            r = place.ask("GET", "/settings", reader)
            listed = {s["key"]: s for s in r.get_json()["settings"]}
            self.assertEqual((listed["LOG_FORMAT"]["value"], listed["LOG_FORMAT"]["source"], listed["LOG_FORMAT"]["may_change"]),
                             ("json", "env", False))
            self.assertEqual(listed["DATABASE_PASSWORD"]["value"], "")
            r = place.ask("PUT", "/settings/METRICS", token, json={"value": "off"})
            self.assertEqual(r.get_json(), {"key": "METRICS", "value": "off", "source": "db"})
            self.assertEqual(place.ask("PUT", "/settings/METRICS", reader, json={"value": "on"}).status_code, 403)
            r = place.ask("PUT", "/settings/LOG_FORMAT", token, json={"value": "text"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "setting_fixed"))
            r = place.ask("DELETE", "/settings/METRICS", token)
            self.assertEqual(r.get_json(), {"key": "METRICS", "value": "on", "source": "default"})
            r = place.ask("DELETE", "/settings/NOPE", token)
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (404, "no_setting"))

    def test_database(self):
        with Place() as place:
            token = place.token()
            r = place.ask("GET", "/server/database", token)
            got = r.get_json()
            self.assertEqual((got["dialect"], got["state"], got["source"], got["schema"] == got["code_schema"]),
                             ("sqlite", "ok", "default", True))
            r = place.ask("POST", "/server/database/test", token)
            self.assertTrue(r.get_json()["ok"])
            r = place.ask("POST", "/server/database/test", token, json={"url": "postgres://u@127.0.0.1:9/n"})
            self.assertEqual((r.get_json()["ok"], r.get_json()["why"]), (False, "refused"))
            r = place.ask("POST", "/server/database/test", token, json={"url": "oracle://x"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (400, "bad_address"))
            r = place.ask("PUT", "/server/database", token, json={"tls": "verify"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "sqlite"))
            r = place.ask("POST", "/server/database/move", token, json={"url": "sqlite:" + place.db})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "same_database"))
            r = place.ask("GET", "/server/database/dump", token)
            self.assertEqual(r.status_code, 200)
            first = r.get_data(as_text=True).splitlines()[0]
            r.close()
            self.assertTrue(first.startswith("{"))
            # The dump's file goes once it has been sent.
            self.assertEqual([n for n in os.listdir(place.path("data/backups")) if n.startswith(".opendmtq-dump-")], [])
        with Place("docker") as place:
            token = place.token()
            r = place.ask("POST", "/server/database/move", token, json={"url": "sqlite:/elsewhere.db3"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "by_command"))
            self.assertIn("./opendmtq db move <address>", r.get_json()["error"]["message"])

    def test_cache_and_https(self):
        with Place() as place:
            token = place.token()
            got = place.ask("GET", "/server/cache", token).get_json()
            self.assertEqual((got["kind"], got["state"], got["source"]), ("none", "none", "default"))
            r = place.ask("POST", "/server/cache/test", token)
            self.assertEqual((r.get_json()["ok"], r.get_json()["why"]), (False, "none"))
            r = place.ask("POST", "/server/cache/empty", token)
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "cache_unreachable"))
            r = place.ask("PUT", "/server/cache", token, json={"url": "redis://127.0.0.1:9/0"})
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "cache_unreachable"))
            self.assertEqual(place.ask("GET", "/server/https", token).get_json()["state"], "host")
            # API-346: a host install has no HTTPS door: the check refused as the command line's is, no check run.
            with mock.patch.object(https_card, "check_command", lambda: self.fail("a check ran")):
                r = place.ask("POST", "/server/https/check", token, json={"cert": "/c.pem", "key": "/k.pem"})
                self.assertEqual((r.status_code, r.get_json()["error"]["code"], r.get_json()["error"]["message"]),
                                 (409, "no_https", "This install answers on plain HTTP alone: it has no HTTPS door for a "
                                                   "certificate."))
                csrf = place.sign_in()
                r = place.client.post("/opendmtq/admin/server/settings/https/check", follow_redirects=True,
                                      data={"csrf": csrf, "cert_path": "/c.pem", "key_path": "/k.pem"})
                self.assertIn("This install answers on plain HTTP alone: it has no HTTPS door for a certificate.",
                              r.get_data(as_text=True))
        with Place("docker") as place:
            token = place.token()
            r = place.ask("DELETE", "/server/cache", token)
            self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (409, "by_command"))

    def test_every_route_of_the_card_has_its_handler(self):
        for name in ("settings_get", "settings_put", "settings_delete", "server_database_get", "server_database_put",
                     "server_database_test", "server_database_move", "server_database_migrate", "server_database_dump",
                     "server_cache_get", "server_cache_test", "server_cache_put", "server_cache_delete",
                     "server_cache_empty", "server_https_get"):
            self.assertIn(name, api.HANDLERS)
            self.assertIn(name, admin.api_routes.by_name())


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class OneSize(unittest.TestCase):
    """ADM-475: SQLite with its write-ahead log and the log's shared memory beside it (a connection holds them open): the
    Database tile, its details, the API and the Server page's data table tell one size, the three files'. Before: the tile,
    the details and the API counted the file and its log, the table the shared memory too (560.1 KB beside 592.1 KB)."""

    def test_the_database_tile_and_the_data_table_tell_one_size(self):
        place = Place()
        # The data table finds the database where the server's environment says it is.
        place.env["OPENDMTQ_DB"] = place.db
        with place:
            held = sqlite3.connect(place.db)
            try:
                held.execute("PRAGMA journal_mode=WAL")
                held.execute("CREATE TABLE IF NOT EXISTS SizeCheck (n INTEGER)")
                held.execute("INSERT INTO SizeCheck VALUES (1)")
                held.commit()
                files = [place.db + suffix for suffix in ("", "-wal", "-shm")]
                self.assertTrue(all(os.path.exists(f) for f in files), files)
                token = place.token()
                place.sign_in()
                page = place.page()
                # The tile with its details, and the data table's database row: one size, drawn alike.
                tile = page[page.index('id="set-db"'):page.index('id="set-cache"')]
                row = page[page.index('id="part-database"'):]
                row = row[:row.index("</tr>")]
                told = re.search(r'<td class="r size"[^>]*>([^<]+)</td>', row).group(1)
                self.assertIn(told, tile)
                # The API's, in bytes: the three files' at that moment.
                size = place.ask("GET", "/server/database", token).get_json()["size"]
                self.assertEqual(size, sum(os.path.getsize(f) for f in files))
                self.assertEqual(size, dbm.file_size(place.db))
            finally:
                held.close()


class RouteWords(unittest.TestCase):
    """ADM-474: each of the card's routes says which page action it is, in the page's own words, and the restore's says
    what a server with nothing of its own yet takes from the backup. Before: the card's old groups and their buttons ("as
    the Database group's Move does"), and a restore that named only the accounts and the webhooks."""

    def setUp(self):
        # The table alone: it needs nothing but the standard library.
        spec = importlib.util.spec_from_file_location("api_routes_alone", os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "opendmtq_tools", "admin", "api_routes.py"))
        self.table = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.table)

    def test_each_route_names_its_page_action_as_the_page_does(self):
        en = strings.STRINGS["en"]
        said = {r.name: r.summary for r in self.table.ROUTES}
        # Each route's page action: the tile's button, and the choice or the button in its sheet or its details.
        expected = {
            "settings_put": [en["mon.go"], en["mon.save"]],
            "server_database_get": ["Database tile"],
            "server_database_put": [en["db.go"], en["db.what_change"]],
            "server_database_test": [en["db.test"], en["db.go"]],
            "server_database_move": [en["db.go"], en["db.move"]],
            "server_cache_get": ["Cache tile"],
            "server_cache_test": [en["cache.test"], en["cache.go_on"], en["cache.go_change"]],
            "server_cache_put": [en["cache.go_on"], en["cache.go_change"]],
            "server_cache_delete": [en["cache.off"]],
            "server_cache_empty": [en["cache.empty"]],
            "server_https_check": [en["https.go"]],
        }
        for name, words in expected.items():
            for w in words:
                self.assertIn(w, said[name], name)
        # The card's sections, routes and shapes name no group of the card's any more.
        with open(self.table.__file__, encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"\b(Database|Cache|HTTPS|Monitoring) group\b|as the group (shows|says)")

    def test_the_restore_says_what_a_server_with_nothing_of_its_own_takes(self):
        restore = self.table.by_name()["backup_restore"].doc
        for words in ("the API's tokens, the game's sign-ins and the webhooks stay as they are now",
                      "no account, player or play",
                      "takes the backup's API tokens (beside any made on it since), game sign-ins and broadcast switches and "
                      "settings too, and its webhooks where it has none"):
            self.assertIn(words, restore)


class Parts(unittest.TestCase):
    """ADM-472: the Settings card's parts take no other page's class. A rule of admin.css that starts at a single class (it
    draws that class wherever it is) whose class the card's markup and another page's markup both use draws both: it must
    be one of the admin pages' common parts, which mean the same on every page. Before: the card's choice cards (.pick)
    drew the Server page's data table's checkbox column, and its address-and-port pair (.pair) the Broadcasts page's two
    choices."""

    # The admin pages' common parts, the same thing on every page that has them. With them the tile's own parts (its plate,
    # its head with the mark's socket and the mark, its name, its state, its sentence), which the setup's first step draws
    # its three files with, and the move's list of stages, which an import's and a build's waits draw theirs with
    # (job_wait.html): drawn the same there by intent.
    # A job's stages and its log behind Details look alike wherever a job is followed (an import, a build, a move). A few
    # answers to choose one of are the same cards wherever they are asked (the broadcasts' quality, which group is meant).
    SHARED = {"btn", "btn-primary", "card", "check", "field", "flash", "input", "kv", "lamp", "lead", "log",
              "set-tile", "tile-head", "tile-ico", "ico", "tile-name", "set-state", "tile-sum", "moving", "job-log", "job-more",
              "choices", "choice",
              # A press said as words, and the way on to the whole of what a card has the first of.
              "linkish", "tile-more"}
    # The Sign-in page is made of the card's parts by intent (its tiles, its sheets' steps), its own ones beside them.
    CARD = ("settings_card.html", "settings_sheets.html", "settings_cert.html", "settings_macros.html",
            "signin.html", "signin_sheets.html", "signin_macros.html",
            # So are the Game page and its sheets, which the Songs page and a player's page open too.
            "game.html", "goals_sheets.html", "goals_macros.html", "mail_sheet.html", "lock_sheet.html", "charts_look.html")

    @staticmethod
    def classes(text):
        """Every whole class a template's markup names (a value a {{ }} or {% %} gives is not a whole name)."""
        found = set()
        for value in re.findall(r'class="([^"]*)"', text):
            for name in re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " \0 ", value).split():
                if "\0" not in name and re.fullmatch(r"-?[_a-zA-Z][\w-]*", name):
                    found.add(name)
        return found

    @staticmethod
    def leading(css):
        """The classes rules start at alone: a selector whose first part (before any space, >, + or ~) names one class."""
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        found = set()
        for selectors in re.findall(r"([^{}]+)\{", css):
            if selectors.strip().startswith("@"):
                continue
            # The list's selectors, split at the commas that are not in a :not() or :has().
            depth, part, parts = 0, "", []
            for ch in selectors:
                depth += {"(": 1, ")": -1}.get(ch, 0)
                if ch == "," and depth == 0:
                    parts.append(part)
                    part = ""
                else:
                    part += ch
            parts.append(part)
            for selector in parts:
                flat = re.sub(r"\((?:[^()]|\([^()]*\))*\)", "", selector).strip()
                first = re.split(r"\s*[\s>+~]\s*", flat)[0] if flat else ""
                names = re.findall(r"\.(-?[_a-zA-Z][\w-]*)", first)
                if len(names) == 1:
                    found.add(names[0])
        return found

    def test_a_list_field_draws_one_arrow_in_every_browser(self):
        # ADM-476: the list field's chevron is a background image of admin.css's; where the browser draws the list's own
        # arrow (appearance: base-select, the site's ::picker-icon: Chrome and Edge 135 and later), admin.css takes it off
        # again and the room it kept (before: two arrows side by side in a current Chrome, the longest name cut short).
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "opendmtq_tools", "admin")
        with open(os.path.join(folder, "static", "admin.css"), encoding="utf-8") as f:
            css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
        start = css.find("@supports (appearance: base-select)")
        self.assertNotEqual(start, -1, "no rule for the browsers that draw the list's own arrow")
        # The block's end: its braces counted.
        depth, end = 0, css.index("{", start)
        for i in range(end, len(css)):
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            if depth == 0:
                end = i
                break
        inside, outside = css[start:end], css[:start] + css[end:]
        drawn = [body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", outside)
                 if re.search(r"(^|,)\s*select\.input\s*($|,)", sel.strip()) and "url(" in body]
        self.assertTrue(drawn, "the list field's chevron is no longer admin.css's own: this test has nothing to hold")
        undone = [body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", inside)
                  if re.search(r"(^|,)\s*select\.input\s*($|,)", sel.strip()) and "background-image" in body
                  and "url(" not in body and "padding-right" in body]
        self.assertTrue(undone, "where the browser draws the arrow, the chevron and its room stay too")

    def test_the_cards_parts_take_no_other_pages_class(self):
        # The admin pages' own folder, beside these tests (no Flask needed to read it).
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "opendmtq_tools", "admin")
        templates = os.path.join(folder, "templates")
        card, others = set(), {}
        for name in sorted(os.listdir(templates)):
            with open(os.path.join(templates, name), encoding="utf-8") as f:
                text = f.read()
            # A sheet another page holds (the first setup's other database) is the card's own part there.
            if name not in self.CARD:
                text = re.sub(r'<dialog class="sheet"[\s\S]*?</dialog>', "", text)
            names = self.classes(text)
            if name in self.CARD:
                card |= names
            else:
                for n in names:
                    others.setdefault(n, set()).add(name)
        with open(os.path.join(folder, "static", "admin.css"), encoding="utf-8") as f:
            leading = self.leading(f.read())
        taken = {n: sorted(others[n]) for n in card & leading if n in others and n not in self.SHARED}
        self.assertEqual(taken, {})


class Words(unittest.TestCase):
    """The card's lines are in the pages' one table, in both languages."""

    def test_merged(self):
        from opendmtq_tools import strings_settings
        for lang, table in strings_settings.STRINGS.items():
            for key, words in table.items():
                self.assertEqual(strings.STRINGS[lang][key], words, key)
        self.assertEqual(set(strings_settings.STRINGS["en"]), set(strings_settings.STRINGS["ko"]))
        # No key of the card's is in the pages' own table too (the merge would hide one of them): the card's groups are
        # its own.
        with open(strings.__file__, encoding="utf-8") as f:
            own = set(re.findall(r'^\s+"((?:set|db|cache|mon|https)\.[\w.]+)":', f.read(), re.M))
        self.assertEqual(own, set())
        self.assertTrue(all(k.split(".")[0] in ("set", "db", "cache", "mon", "https") for k in strings_settings.STRINGS["en"]))


if __name__ == "__main__":
    unittest.main()
