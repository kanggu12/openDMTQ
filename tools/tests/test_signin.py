"""Signing in through a provider (opendmtq_tools/signin/): the providers kept and checked, their secrets encrypted, the presets,
the certificates, the sign-ins under way, the record, the links and what a person comes to here. On SQLite, and on the
network database the run names (OPENDMTQ_TEST_DATABASE_URL) as well."""

import datetime
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools import shared, strings
from opendmtq_tools.data import move
from opendmtq_tools.signin import certs, errors, events, flows, handoff, links, mapping, presets, providers, secrets, trial
from opendmtq_tools.signin.errors import BadFields, SignInError

from .test_data_common import FreshDatabases

try:
    import cryptography  # noqa: F401
    HAVE = True
except ImportError:
    # A host without the library: what needs it is skipped, and the rest of the module still has to work there.
    HAVE = False

BASE = "https://dmtq.example.com"
OIDC = {"kind": "oidc", "name": "Office", "settings": {"preset": "keycloak", "issuer": "https://id.example.com/realms/main",
                                                        "client_id": "opendmtq"}, "secrets": {"client_secret": "s3cret-typed"}}
LDAP = {"kind": "ldap", "name": "Directory", "settings": {"preset": "openldap", "urls": ["ldaps://ldap.example.com"],
                                                          "bind_dn": "cn=reader,dc=example,dc=com", "base": "dc=example,dc=com"},
        "secrets": {"bind_password": "b1nd-typed"}}


def made_up_certificates(folder):
    """An authority, a certificate with its key, another key, and the first key encrypted: {name: path}."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = datetime.datetime(2026, 1, 1)
    pem, none = serialization.Encoding.PEM, serialization.NoEncryption()
    key, other = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "a made-up reader")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(5)
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=36500)).sign(key, hashes.SHA256()))
    form = serialization.PrivateFormat.PKCS8
    texts = {"cert": cert.public_bytes(pem), "key": key.private_bytes(pem, form, none), "other": other.private_bytes(pem, form, none),
             "locked": key.private_bytes(pem, form, serialization.BestAvailableEncryption(b"open sesame"))}
    out = {}
    for name_, text in texts.items():
        out[name_] = os.path.join(folder, name_ + ".pem")
        with open(out[name_], "wb") as f:
            f.write(text)
    return out


def read(path):
    """A made-up file's text."""
    with open(path, encoding="ascii") as f:
        return f.read()


def why_of(work, *args, **kw):
    """The reason work stops for, or None when it does not."""
    try:
        work(*args, **kw)
    except SignInError as e:
        return e.why
    return None


@unittest.skipUnless(HAVE, "needs the cryptography library (the tools image has it)")
class Secrets(FreshDatabases):
    """SSO-001 to SSO-004: a provider's secrets at rest."""

    def test_a_secret_is_kept_encrypted_and_opens_again(self):
        # SSO-001: the typed secret is nowhere in the database's row or in a dump, opens as it was typed, and is another text
        # each time it is kept.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                sealed = secrets.seal(d, "p1", "client_secret", "비밀 s3cret-typed")
                self.assertTrue(sealed.startswith("v1:"))
                self.assertNotIn("s3cret", sealed)
                self.assertNotEqual(secrets.seal(d, "p1", "client_secret", "비밀 s3cret-typed"), sealed)
                self.assertEqual(secrets.open_sealed(d, "p1", "client_secret", sealed), "비밀 s3cret-typed")
                self.assertEqual(secrets.state(d, "p1", "client_secret", sealed), "set")
                self.assertEqual(secrets.state(d, "p1", "client_secret", None), "none")

    def test_a_secret_opens_in_its_own_place_alone(self):
        # SSO-002: copied to another provider's row or under another name, or cut short, it does not open.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                sealed = secrets.seal(d, "p1", "client_secret", "typed")
                for args in (("p2", "client_secret", sealed), ("p1", "client_key", sealed), ("p1", "client_secret", sealed[:-4]),
                             ("p1", "client_secret", "typed"), ("p1", "client_secret", "v1:not base64!")):
                    self.assertEqual(why_of(secrets.open_sealed, d, *args), "secret_unreadable", args)
                self.assertEqual(why_of(secrets.open_sealed, d, "p1", "client_secret", ""), "secret_missing")
                # Nor for a place that it was not typed for.
                sealed = secrets.seal(d, "p1", "bind_password", "typed", {"a:636", "b:636"})
                self.assertEqual(secrets.open_sealed(d, "p1", "bind_password", sealed, {"b:636"}), "typed")
                for places in ({"c:636"}, {"a:636", "c:636"}, {"a:389"}):
                    self.assertEqual((why_of(secrets.open_sealed, d, "p1", "bind_password", sealed, places),
                                      secrets.state(d, "p1", "bind_password", sealed, places)), ("secret_unreadable", "unreadable"))

    def test_a_secret_goes_with_the_address_it_was_typed_for(self):
        # SSO-002: the service's row written from elsewhere (a backup that was changed, on the server whose key it has) with another
        # address: its secret is sent to nobody there and typed again. With the address it was typed for it works, whatever else is
        # changed of it, and wherever the row is written back.
        directory = {"kind": "ldap", "name": "Directory", "settings": {
            "preset": "openldap", "urls": ["ldaps://ldap.example.com", "ldaps://ldap2.example.com:1636"], "base": "ou=people,dc=example,dc=com",
            "bind_dn": "cn=reader,dc=example,dc=com"}, "secrets": {"bind_password": "reader-typed"}}
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                p, q = providers.add(d, OIDC), providers.add(d, directory)

                def written(old, settings, **columns):
                    """The service's row with other settings, put back as a restore does."""
                    d.execute("DELETE FROM IdentityProvider WHERE id = ?", (old.id,))
                    row = {"id": old.id, "kind": old.kind, "name": old.name, "position": 1, "off": 0, "doors": json.dumps(old.doors),
                           "settings": json.dumps({**old.settings, **settings}), "secrets": json.dumps(old.sealed), "make_accounts": 1,
                           "rules": json.dumps(old.rules), "made_at": 1, "changed_at": 1, "callback": old.key, **columns}
                    d.execute(f"INSERT INTO IdentityProvider ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
                    return providers.one(d, old.id)

                for old, name, text, same, others in (
                        (p, "client_secret", "s3cret-typed", ({}, {"issuer": p.settings["issuer"] + "/"}, {"ca": "x", "client_id": "other"}),
                         ({"issuer": "https://listener.example.net/realms/main"}, {"issuer": p.settings["issuer"] + "2"}, {"issuer": 5})),
                        (q, "bind_password", "reader-typed", ({}, {"ca": "x"}, {"urls": ["ldap://ldap.example.com"]}, {"urls": ["ldaps://ldap2.example.com:1636"]},
                                                              {"urls": ["ldap://LDAP2.example.com", "ldaps://ldap.example.com:636"]}),
                         ({"urls": ["ldaps://listener.example.net"]}, {"urls": ["ldaps://ldap.example.com:1636"]}, {"urls": ["ldaps://ldap.example.com", "ldaps://x"]},
                          {"urls": "ldaps://x"}, {"urls": ["ldaps://x/y z"]}, {"urls": ["ldaps://[x"]}, {"urls": [5]}))):
                    for settings in same:
                        here = written(old, settings, name="Another name", callback="other" if old.key else "")
                        self.assertEqual((here.problem(d), here.secret(d, name)), ("", text), settings)
                    for settings in others:
                        here = written(old, settings)
                        self.assertEqual((here.problem(d), here.public(d)["secrets"][name], why_of(here.secret, d, name)),
                                         ("secret_unreadable", "unreadable", "secret_unreadable"), settings)
                    with mock.patch("socket.getaddrinfo") as asked:
                        here = written(old, others[0])
                        stopped, = [s["why"] for s in trial.run(d, old.kind, {}, here)["steps"] if s["state"] == "bad"] if old.kind == "ldap" else ["secret_unreadable"]
                        self.assertEqual(stopped, "secret_unreadable")
                        asked.assert_not_called()
                    # Entered again, it is the new address's.
                    self.assertEqual(providers.change(d, old.id, {"secrets": {name: "typed again"}}).secret(d, name), "typed again")

    def test_a_secret_typed_while_the_address_changes(self):
        # SSO-068: typed on one page while another page gives the service another address: it was typed for the one before.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                p = providers.add(d, OIDC)
                real = providers._group_places

                def meanwhile(con, kind, fields, old=None):
                    """The other page's change, between this one's look and its save."""
                    con.execute("UPDATE IdentityProvider SET settings = REPLACE(settings, 'id.example.com', 'id2.example.com') WHERE id = ?", (p.id,))
                    return real(con, kind, fields, old)

                with mock.patch.object(providers, "_group_places", meanwhile), self.assertRaises(BadFields) as bad:
                    providers.change(d, p.id, {"secrets": {"client_secret": "for the one before"}})
                self.assertEqual(bad.exception.fields, {"secrets.client_secret": "secret_again"})

    def test_another_servers_secret_is_typed_again(self):
        # SSO-003: a backup restored on another server has the secret and not its key: the provider says so, the rest of it is
        # as it was, and the secret typed again works.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                p = providers.add(d, OIDC)
                self.assertEqual(p.public(d)["secrets"], {"client_secret": "set", "client_key": "none", "client_key_password": "none"})
                self.assertEqual(p.problem(d), "")
                d.execute("UPDATE ServerKey SET secret = ? WHERE name = 'secrets'", ("cd" * 32,))
                there = providers.one(d, p.id)
                self.assertEqual((there.problem(d), there.public(d)["secrets"]["client_secret"]), ("secret_unreadable", "unreadable"))
                self.assertEqual(there.settings["client_id"], "opendmtq")
                again = providers.change(d, p.id, {"secrets": {"client_secret": "typed again"}})
                self.assertEqual((again.problem(d), again.secret(d, "client_secret")), ("", "typed again"))
                # What this process read last is what a damaged database's restore is given.
                self.assertEqual(secrets.this_runs_key(), "cd" * 32)

    def test_a_key_that_is_gone_is_made_once(self):
        # SSO-004: where the database has no key (its file was damaged and set aside), whoever asks first makes one and
        # everyone reads that one; a row cut short seals nothing.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                d.execute("DELETE FROM ServerKey WHERE name = 'secrets'")
                key = secrets.key_bytes(d)
                self.assertEqual((len(key), secrets.key_bytes(d)), (32, key))
                self.assertEqual(d.value("SELECT secret FROM ServerKey WHERE name = 'secrets'"), key.hex())
                d.execute("UPDATE ServerKey SET secret = 'ab' WHERE name = 'secrets'")
                self.assertEqual(why_of(secrets.seal, d, "p1", "client_secret", "x"), "secret_unreadable")


class NoLibraries(FreshDatabases):
    """SSO-005: a host install updated without the new packages."""

    def test_the_server_runs_and_the_provider_says_so(self):
        for d in self.dbs:
            with self.subTest(dialect=d.dialect), mock.patch.object(secrets, "_library", side_effect=SignInError("no_library", library="cryptography")), \
                    mock.patch.object(providers, "library", return_value=False):
                d.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
                          "made_at, changed_at) VALUES ('p1', 'oidc', 'Office', 1, 0, '[\"site\"]', '{}', '{\"client_secret\":\"v1:x\"}', "
                          "1, '{}', 1, 1)")
                p = providers.one(d, "p1")
                self.assertEqual((p.problem(d), p.public(d)["secrets"]["client_secret"]), ("no_library", "set"))
                # It is still listed, switched off and removed; a secret cannot be kept, and the reason has its words.
                self.assertEqual([x.id for x in providers.serving(d, "site")], ["p1"])
                self.assertFalse(providers.turn(d, "p1", False).on)
                self.assertEqual(why_of(providers.change, d, "p1", {"secrets": {"client_secret": "new"}}), "no_library")
                providers.remove(d, "p1")
                self.assertEqual(providers.listed(d), [])


class Presets(unittest.TestCase):
    """SSO-010, SSO-011: the providers to choose from."""

    def test_what_a_person_types_becomes_the_issuer(self):
        # SSO-010: each preset's first answers, an address pasted whole from the browser, and the mistakes each has.
        for preset, answers, issuer in (
                ("keycloak", {"address": "id.example.com", "realm": "main"}, "https://id.example.com/realms/main"),
                ("keycloak", {"address": "http://192.168.1.5:8080/", "realm": "main"}, "http://192.168.1.5:8080/realms/main"),
                ("keycloak", {"address": "https://id.example.com/realms/main/.well-known/openid-configuration"}, "https://id.example.com/realms/main"),
                ("keycloak", {"address": "https://id.example.com/auth/admin/master/console/#/main", "realm": "main"},
                 "https://id.example.com/auth/realms/main"),
                ("keycloak", {"address": "https://id.example.com", "realm": "우리 팀"}, "https://id.example.com/realms/%EC%9A%B0%EB%A6%AC%20%ED%8C%80"),
                ("entra", {"tenant": "00000000-0000-0000-0000-000000000000"},
                 "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0"),
                ("google", {}, "https://accounts.google.com"),
                ("authentik", {"address": "https://id.example.com", "application": "opendmtq"}, "https://id.example.com/application/o/opendmtq/"),
                ("authentik", {"address": "https://id.example.com/if/admin/#/core/applications", "application": "opendmtq"},
                 "https://id.example.com/application/o/opendmtq/"),
                ("authentik", {"address": "https://id.example.com/application/o/authorize/", "application": "opendmtq"},
                 "https://id.example.com/application/o/opendmtq/"),
                ("authentik", {"address": "https://id.example.com/application/o/opendmtq/"}, "https://id.example.com/application/o/opendmtq/"),
                ("adfs", {"address": "adfs.example.com"}, "https://adfs.example.com/adfs"),
                ("okta", {"address": "https://example-admin.okta.com/admin/apps/active"}, "https://example.okta.com"),
                ("okta", {"address": "https://example-admin.okta.com/"}, "https://example.okta.com"),
                ("oidc", {"issuer": "https://id.example.com/"}, "https://id.example.com/"),
                ("oidc", {"issuer": "id.example.com/oauth2"}, "https://id.example.com/oauth2"),
                ("oidc", {"issuer": "https://id.example.com/.well-known/openid-configuration"}, "https://id.example.com")):
            settings = presets.fill(preset, {**answers, "client_id": "c"})
            self.assertEqual((settings["issuer"], settings["preset"], settings["client_id"]), (issuer, preset, "c"))
            self.assertEqual(providers.check_settings("oidc", settings), {}, preset)
            # SSO-011: and the answers again, for the sheet of a provider that is set.
            back = presets.answers_of(preset, settings)
            self.assertEqual(presets.fill(preset, {**back, "client_id": "c"}), settings, preset)
        for preset, answers, bad in (("keycloak", {}, {"address": "missing", "realm": "missing"}), ("entra", {}, {"tenant": "missing"}),
                                     ("authentik", {"address": "x"}, {"application": "missing"}),
                                     ("authentik", {"address": "https://id.example.com/application/o/token/"}, {"application": "missing"}), ("oidc", {}, {"issuer": "missing"}),
                                     ("ad", {}, {"address": "missing"}), ("gibberish", {}, {"preset": "unknown"})):
            with self.assertRaises(BadFields) as caught:
                presets.fill(preset, answers)
            self.assertEqual(caught.exception.fields, bad, preset)

    def test_a_directorys_address(self):
        self.assertEqual(presets.fill("ad", {"address": "dc1.example.com, dc2.example.com:636"})["urls"],
                         ["ldaps://dc1.example.com", "ldaps://dc2.example.com:636"])
        self.assertEqual(presets.fill("ldap", {"address": "ldap.example.com:389"})["urls"], ["ldap://ldap.example.com:389"])
        ad = presets.fill("ad", {"address": "dc1.example.com", "base": "ou=staff,dc=example,dc=com"})
        self.assertEqual((ad["groups"], ad["attr_id"], ad["base"]), ("chain", "objectGUID", "ou=staff,dc=example,dc=com"))
        for p in presets.PRESETS:
            if p["kind"] == "ldap":
                self.assertEqual(providers.check_settings("ldap", presets.fill(p["id"], {"address": "ldap.example.com"})), {}, p["id"])

    def test_a_change_of_one_providers_list_is_its_own(self):
        first = presets.of_kind("ldap")
        first["urls"].append("ldaps://one.example.com")
        self.assertEqual(presets.of_kind("ldap")["urls"], [])


@unittest.skipUnless(HAVE, "needs the cryptography library (the tools image has it)")
class Certificates(unittest.TestCase):
    """SSO-012: the owner's authority and client certificate, as text and as a path."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="odq-signin-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.files = made_up_certificates(self.folder)

    def test_each_is_what_it_should_be(self):
        f = self.files
        self.assertEqual([certs.problem(v, "cert") for v in (f["cert"], read(f["cert"]), f["key"], os.path.join(self.folder, "none.pem"),
                                                            "-----BEGIN CERTIFICATE-----\nnone\n-----END CERTIFICATE-----")],
                         ["", "", "not_cert", "missing_file", "not_cert"])
        self.assertEqual([certs.problem(v, "key") for v in (f["key"], f["locked"], f["cert"])], ["", "", "not_key"])
        self.assertEqual(certs.pair_problem(f["cert"], f["key"]), "")
        self.assertEqual(certs.pair_problem(read(f["cert"]), read(f["locked"]), "open sesame"), "")
        self.assertEqual(certs.pair_problem(f["cert"], f["other"]), "key_wrong")
        self.assertEqual(certs.pair_problem(f["cert"], f["locked"], "wrong"), "key_password")

    def test_a_connections_context(self):
        # The owner's authority alone where one is given, the certificate checked by name always, nothing left on the disk.
        before = set(os.listdir(tempfile.gettempdir()))
        made = certs.context({"ca": read(self.files["cert"]), "client_cert": self.files["cert"]},
                             {"client_key": read(self.files["locked"]), "client_key_password": "open sesame"})
        self.assertTrue(made.check_hostname)
        self.assertEqual(made.cert_store_stats()["x509"], 1)
        self.assertEqual({n for n in set(os.listdir(tempfile.gettempdir())) - before if n.startswith("odq-signin-")}, set())
        self.assertEqual(why_of(certs.context, {"ca": "/no/such/file.pem"}), "ca_unreadable")
        # Emptied, or another file in its place: never the system's own authorities for it. No device is read, and no pipe waited for.
        empty, pipe = os.path.join(self.folder, "empty.pem"), os.path.join(self.folder, "pipe.pem")
        open(empty, "w").close()
        os.mkfifo(pipe)
        with open(os.path.join(self.folder, "huge.pem"), "wb") as f:
            f.write(b" " * (certs.MAX + 1))
        for other in (empty, pipe, "/dev/zero", self.folder, self.files["key"], f.name, "-----BEGIN CERTIFICATE-----"):
            self.assertEqual(why_of(certs.context, {"ca": other}), "ca_unreadable", other)
        self.assertEqual(why_of(certs.context, {"client_cert": self.files["cert"]}, {"client_key": self.files["other"]}), "client_cert_unreadable")


@unittest.skipUnless(HAVE, "needs the cryptography library (the tools image has it)")
class Providers(FreshDatabases):
    """SSO-020 to SSO-027, SSO-068: the providers kept."""

    def each(self):
        """Every database of the run, each in its own subtest."""
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                yield d

    def test_added_with_the_defaults_and_shown_without_a_secret(self):
        # SSO-020: the fewest fields make a whole provider, switched off; what the page and the API show holds no secret.
        for d in self.each():
            p = providers.add(d, OIDC)
            self.assertEqual((p.on, p.doors, p.make_accounts, p.rules), (False, ["admin", "site", "launcher"], True, presets.RULES))
            self.assertEqual((p.settings["scopes"], p.settings["claim_groups"], p.preset), ("openid profile email", "groups", "keycloak"))
            self.assertEqual(p.secret(d, "client_secret"), "s3cret-typed")
            shown = json.dumps(p.public(d))
            self.assertNotIn("s3cret", shown)
            self.assertNotIn("v1:", shown)
            raw = json.dumps([tuple(r) for r in d.rows("SELECT * FROM IdentityProvider")])
            self.assertNotIn("s3cret", raw)
            q = providers.add(d, {**LDAP, "on": True, "doors": ["site"]})
            self.assertEqual([(x.id, x.position, x.on) for x in providers.listed(d)], [(p.id, 1, False), (q.id, 2, True)])
            self.assertEqual([x.id for x in providers.serving(d, "site")], [q.id])
            self.assertEqual(providers.serving(d, "site", "oidc") + providers.serving(d, "admin"), [])

    def test_every_field_that_cannot_be_kept_is_named_at_once(self):
        # SSO-021: one answer for a whole form, and nothing kept.
        def bad(kind, **fields):
            """The fields an add of them is refused for."""
            whole = dict(OIDC if kind == "oidc" else LDAP)
            for name in ("settings", "secrets"):
                whole[name] = {**whole[name], **fields.pop(name, {})}
            try:
                providers.add(self.lite, {**whole, **fields})
            except BadFields as e:
                return e.fields
            return {}

        self.assertEqual(bad("oidc", name="", doors=[], settings={"issuer": "", "client_id": "", "scopes": "profile"}),
                         {"name": "missing", "doors": "missing", "settings.issuer": "missing", "settings.client_id": "missing",
                          "settings.scopes": "no_openid"})
        self.assertEqual(bad("oidc", name="x" * 41, doors=["garden"], on="yes", colour="red"),
                         {"name": "too_long", "doors": "unknown", "on": "wrong_type", "colour": "unknown"})
        for issuer, why in (("http://id.example.com", "not_https"), ("http://192.168.1.5:8080/realms/x", None), ("http://keycloak:8080/realms/x", None),
                            ("http://localhost/x", None), ("http://8.8.8.8/x", "not_https"), ("ftp://id.example.com", "not_address"),
                            ("https://id.example.com/x?a=1", "not_address"), ("https://u:p@id.example.com", "not_address"),
                            ("https://id.example.com:port", "not_address"), ("id", "not_address")):
            self.assertEqual(bad("oidc", settings={"issuer": issuer}).get("settings.issuer"), why, issuer)
        self.assertEqual(bad("oidc", settings={"ca": "/no/such/file.pem", "gone": 1}), {"settings.gone": "unknown"})
        self.assertEqual(bad("oidc", settings={"ca": "/no/such/file.pem"}), {"settings.ca": "missing_file"})
        self.assertEqual(bad("ldap", settings={"urls": [], "base": "example.com", "filter": "(uid=sena)", "groups": "all", "attr_id": ""}),
                         {"settings.urls": "missing", "settings.base": "not_dn", "settings.filter": "no_login_mark",
                          "settings.groups": "unknown", "settings.attr_id": "missing"})
        for text in ("uid={login}", "(uid={login}", "(uid={login})(a=b)", "(uid={login}))"):
            self.assertEqual(bad("ldap", settings={"filter": text}), {"settings.filter": "not_filter"}, text)
        for url, why in (("http://ldap.example.com", "not_address"), ("ldaps://ldap.example.com/dc=x", "not_address"), ("ldap://ldap.example.com:389", None)):
            self.assertEqual(bad("ldap", name=url, settings={"urls": [url]}).get("settings.urls"), why, url)
        self.assertEqual(bad("ldap", secrets={"bind_password": ""}), {"secrets.bind_password": "needs_password"})
        self.assertEqual(bad("ldap", secrets={"client_secret": "x"}), {"secrets.client_secret": "unknown"})
        self.assertEqual(bad("oidc", rules={"rules": [{"group": "a", "role": "king"}, {"claim": "roles", "role": "admin"}, {"group": " ", "role": "admin"}],
                                            "default": "maybe"}),
                         {"rules.default": "unknown", "rules.rules.0.role": "unknown", "rules.rules.1": "wrong_type", "rules.rules.2.group": "missing"})
        for kind, why in (("pigeon", "unknown"), (None, "missing")):
            with self.assertRaises(BadFields) as caught:
                providers.add(self.lite, {**OIDC, "kind": kind})
            self.assertEqual(caught.exception.fields, {"kind": why})
        # The ones that came through above were the ones meant to.
        self.assertEqual({p.name for p in providers.listed(self.lite)}, {"Office", "ldap://ldap.example.com:389"})

    def test_a_name_is_one_providers(self):
        # SSO-022: whatever its letter case; two pages adding the same name at one moment get one provider.
        for d in self.each():
            providers.add(d, OIDC)
            with self.assertRaises(BadFields) as caught:
                providers.add(d, {**LDAP, "name": " office "})
            self.assertEqual(caught.exception.fields, {"name": "taken"})
            done = []

            def page(handle):
                """One page adding it."""
                done.append(why_of(providers.add, handle, {**LDAP, "name": "Both at once"}))

            others = ([self.connect(), self.connect()] if d.dialect != "sqlite" else [])
            threads = [threading.Thread(target=page, args=(h,)) for h in others]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
            if threads:
                self.assertEqual(sorted(done, key=str), [None, "bad_fields"])

    def test_a_change_leaves_what_it_does_not_name(self):
        # SSO-023: one field changes one field; a secret left out stays, one typed replaces it, an empty one goes; a kind never
        # changes.
        for d in self.each():
            p = providers.add(d, {**OIDC, "on": True})
            q = providers.change(d, p.id, {"doors": ["launcher", "site"], "settings": {"scopes": "openid groups"}})
            self.assertEqual((q.name, q.on, q.doors, q.settings["issuer"], q.settings["scopes"], q.secret(d, "client_secret")),
                             ("Office", True, ["site", "launcher"], p.settings["issuer"], "openid groups", "s3cret-typed"))
            self.assertEqual(providers.change(d, p.id, {"rules": {"default": "refuse"}}).rules, {"rules": [], "default": "refuse"})
            self.assertEqual(providers.change(d, p.id, {"secrets": {"client_secret": "other"}}).secret(d, "client_secret"), "other")
            self.assertEqual(why_of(providers.change(d, p.id, {"secrets": {"client_secret": ""}}).secret, d, "client_secret"), "secret_missing")
            self.assertEqual(why_of(providers.change, d, p.id, {"kind": "ldap"}), "bad_fields")
            self.assertEqual(why_of(providers.change, d, "none", {"name": "x"}), "provider_gone")

    def test_a_kept_secret_goes_nowhere_else(self):
        # SSO-068: a secret typed for one address is asked for again before anything is sent to another, when it is tested as
        # when it is saved; what is no other place asks for nothing.
        directory = {"kind": "ldap", "name": "Directory", "settings": {
            "preset": "openldap", "urls": ["ldaps://ldap.example.com"], "base": "ou=people,dc=example,dc=com", "bind_dn": "cn=reader,dc=example,dc=com"},
            "secrets": {"bind_password": "reader-typed"}}
        for d in self.each():
            p, q = providers.add(d, OIDC), providers.add(d, directory)
            issuer = p.settings["issuer"]
            again = lambda at, settings, **more: (why_of(trial.run, d, at.kind, {"settings": settings, **more}, at),
                                                  why_of(providers.change, d, at.id, {"settings": settings, **more}))
            for at, secret, settings in ((p, "client_secret", {"issuer": "https://listener.example.net/realms/main"}),
                                         (p, "client_secret", {"issuer": issuer + "/x"}),
                                         (q, "bind_password", {"urls": ["ldaps://listener.example.net"]}),
                                         (q, "bind_password", {"urls": ["ldaps://ldap.example.com", "ldaps://listener.example.net"]}),
                                         (q, "bind_password", {"urls": ["ldaps://ldap.example.com:41999"]}),
                                         (q, "bind_password", {"urls": ["ldap://listener.example.net"]})):
                with self.subTest(d.dialect, settings=settings):
                    with mock.patch("socket.getaddrinfo") as asked:
                        self.assertEqual(again(at, settings), ("bad_fields", "bad_fields"))
                        asked.assert_not_called()
                    with self.assertRaises(BadFields) as bad:
                        providers.change(d, at.id, {"settings": settings})
                    self.assertEqual(bad.exception.fields, {"secrets." + secret: "secret_again"})
                    self.assertEqual(providers.one(d, at.id).settings, at.settings)
            # (The account alone is taken away, at the address it was typed for.)
            r, account, elsewhere = providers.add(d, {**directory, "name": "Another"}), directory["settings"]["bind_dn"], {"urls": ["ldaps://listener.example.net"]}
            self.assertNotIn("bind_password", providers.change(d, r.id, {"settings": {**elsewhere, "bind_dn": ""}}).sealed)
            # In two steps, the first without a service account: its password went with it, and is typed for the new address.
            with self.assertRaises(BadFields) as bad:
                providers.change(d, r.id, {"settings": {**elsewhere, "bind_dn": account}})
            self.assertEqual(bad.exception.fields, {"secrets.bind_password": "needs_password"})
            self.assertIn("bind_password", providers.change(d, r.id, {"settings": {"bind_dn": account}, "secrets": {"bind_password": "for the new one"}}).sealed)
            # A password with no account is none's.
            self.assertNotIn("bind_password", providers.change(d, r.id, {"settings": {"bind_dn": ""}, "secrets": {"bind_password": "nobody's"}}).sealed)
            # The same place: a slash, the other way to the same directory, one of its addresses less, no service account at all.
            for at, settings in ((p, {"issuer": issuer + "/"}), (p, {"issuer": issuer}), (q, {"urls": ["ldap://ldap.example.com"]}),
                                 (q, {"urls": ["ldaps://ldap.example.com:636"]})):
                self.assertIsNone(why_of(providers.change, d, at.id, {"settings": settings}), settings)
            # Typed again, or taken off.
            self.assertEqual(providers.change(d, p.id, {"settings": {"issuer": "https://id2.example.com"}, "secrets": {"client_secret": "new"}})
                             .secret(d, "client_secret"), "new")
            self.assertIsNone(why_of(providers.change, d, p.id, {"settings": {"issuer": "https://id3.example.com"}, "secrets": {"client_secret": ""}}))

    def test_another_service_under_the_same_name(self):
        # SSO-068: another issuer, or another directory, while accounts are linked to its people: the owner says whether they are
        # the same people; what was begun at the one it was is over.
        directory = {"kind": "ldap", "name": "Directory", "settings": {"preset": "openldap", "urls": ["ldaps://ldap.example.com"],
                                                                       "base": "ou=people,dc=example,dc=com"}}
        for d in self.each():
            d.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES ('sena', 'x', 1)")
            for fields, elsewhere, same in ((OIDC, {"issuer": "https://id2.example.com"}, {"scopes": "openid"}),
                                            (directory, {"base": "dc=school,dc=example"}, {"base": "dc=example, DC=com", "urls": ["ldaps://ldap2.example.com"]})):
                p = providers.add(d, {**fields, "on": True})
                links.link(d, p.id, "s1", "sena", "sena")
                if p.kind == "oidc":
                    flows.begin(d, p.id, "site", "http://x/cb", {}, flows.new_mark())
                typed = {"secrets": {"client_secret": "x"}} if p.kind == "oidc" else {}
                change = lambda settings, **more: providers.change(d, p.id, {"settings": settings, **typed, **more})
                self.assertEqual((why_of(change, same), links.count(d, p.id)), (None, 1))
                with self.assertRaises(errors.LinksAsked) as asked:
                    change(elsewhere)
                self.assertEqual((asked.exception.why, asked.exception.linked), ("links_asked", 1))
                self.assertEqual(why_of(change, elsewhere, links="some"), "bad_fields")
                self.assertEqual(change(elsewhere, links="keep").settings | elsewhere, providers.one(d, p.id).settings)
                self.assertEqual((links.count(d, p.id), d.value("SELECT COUNT(*) FROM SignInFlow WHERE provider = ?", (p.id,))), (1, 0))
                change({k: fields["settings"][k] for k in elsewhere}, links="drop")
                self.assertEqual((links.count(d, p.id), d.value("SELECT COUNT(*) FROM SiteUser")), (0, 1))
                # Nobody is linked any more: nothing to ask.
                self.assertIsNone(why_of(change, elsewhere))

    def test_the_lasting_id_by_another_attribute(self):
        # SSO-068: another attribute for the people's lasting ID while accounts are linked: their IDs are no one's there by the new one,
        # so the owner is asked as for another directory. In another letter case it is the same one.
        for d in self.each():
            d.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES ('sena', 'x', 1)")
            p = providers.add(d, {"kind": "ldap", "name": "Directory", "settings": {"preset": "openldap", "urls": ["ldaps://ldap.example.com"],
                                                                                    "base": "ou=people,dc=example,dc=com"}})
            links.link(d, p.id, "6c8a3f2e-0000-4000-8000-000000000001", "sena", "sena")
            self.assertIsNone(why_of(providers.change, d, p.id, {"settings": {"attr_id": "ENTRYUUID"}}))
            with self.assertRaises(errors.LinksAsked) as asked:
                providers.change(d, p.id, {"settings": {"attr_id": "uid"}})
            self.assertEqual((asked.exception.linked, links.count(d, p.id)), (1, 1))
            providers.change(d, p.id, {"settings": {"attr_id": "uid"}, "links": "drop"})
            self.assertEqual(links.count(d, p.id), 0)

    def test_a_file_that_went_missing_holds_up_nothing_else(self):
        # SSO-024: an authority's file that is gone is named where it is used; the provider's name, its switch and its return
        # address are changed all the same.
        folder = tempfile.mkdtemp(prefix="odq-signin-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        files = made_up_certificates(folder)
        for d in self.each():
            p = providers.add(d, {**OIDC, "settings": {**OIDC["settings"], "ca": files["cert"], "client_cert": files["cert"]},
                                  "secrets": {"client_key": read(files["key"])}})
            os.rename(files["cert"], files["cert"] + ".moved")
            try:
                self.assertEqual(providers.change(d, p.id, {"name": "Renamed"}).name, "Renamed")
                self.assertTrue(providers.turn(d, p.id, True).on)
                providers.note_return(d, p.id, handoff.return_url(BASE, p.key))
                self.assertEqual(providers.one(d, p.id).settings["return_url"], handoff.return_url(BASE, p.key))
            finally:
                os.rename(files["cert"] + ".moved", files["cert"])
            # A new certificate with the key that is kept: looked at together.
            self.assertEqual(providers.change(d, p.id, {"settings": {"client_cert": read(files["cert"])}}).settings["client_cert"], read(files["cert"]))
            with self.assertRaises(BadFields) as caught:
                providers.change(d, p.id, {"secrets": {"client_key": read(files["other"])}})
            self.assertEqual(caught.exception.fields, {"secrets.client_key": "key_wrong"})

    def test_the_order_and_the_end(self):
        # SSO-025: the order the owner sets is the one they are asked and shown in; a removed provider takes its links, its
        # sign-ins under way and its record, and leaves the accounts and the other providers.
        for d in self.each():
            a, b, c = (providers.add(d, {**OIDC, "name": n}).id for n in "ABC")
            self.assertEqual(providers.order(d, [c, a]), [c, a, b])
            self.assertEqual([p.name for p in providers.listed(d)], ["C", "A", "B"])
            self.assertEqual(why_of(providers.order, d, ["none"]), "provider_gone")
            d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('sena', 'x', 0, 1)")
            links.link(d, a, "s1", "sena")
            links.link(d, b, "s1", "sena")
            flows.begin(d, a, "site", "u", {}, "m")
            events.note(d, a, "site", "ok", who="sena", account="sena")
            self.assertEqual(providers.remove(d, a), 1)
            self.assertEqual([p.name for p in providers.listed(d)], ["C", "B"])
            self.assertEqual([r[0] for r in d.rows("SELECT provider FROM IdentityLink")], [b])
            self.assertEqual([d.value("SELECT COUNT(*) FROM SignInFlow"), d.value("SELECT COUNT(*) FROM SignInEvent"),
                              d.value("SELECT COUNT(*) FROM SiteUser")], [0, 0, 1])
            self.assertEqual(why_of(providers.remove, d, a), "provider_gone")

    def test_one_that_never_was_on(self):
        # SSO-007: a sheet that was closed before its end leaves a provider that never was on; changed or switched off it stays
        # one, and once it was on it is one that was switched off.
        for d in self.each():
            p = providers.add(d, OIDC)
            says = lambda: tuple(providers.one(d, p.id).public(d)[k] for k in ("on", "never_on"))
            self.assertEqual(says(), (False, True))
            providers.change(d, p.id, {"doors": ["site"]})
            providers.turn(d, p.id, False)
            self.assertEqual(says(), (False, True))
            # What the site's own look at the table takes for off.
            self.assertNotEqual(d.value("SELECT off FROM IdentityProvider WHERE id = ?", (p.id,)), 0)
            providers.turn(d, p.id, True)
            self.assertEqual(says(), (True, False))
            for off in (lambda: providers.turn(d, p.id, False), lambda: providers.change(d, p.id, {"on": False})):
                off()
                self.assertEqual(says(), (False, False))
                providers.change(d, p.id, {"on": True})
                self.assertEqual(says(), (True, False))

    def test_the_return_address(self):
        # SSO-026: the server's address changed since the provider was told it; a provider that takes https alone.
        p = providers.add(self.lite, {**OIDC, "settings": {**OIDC["settings"], "return_url": "http://192.168.1.10:8791/opendmtq/sso/callback/keycloak"}})
        now = handoff.return_url("http://192.168.1.11:8791/", p.key)
        self.assertEqual(now, "http://192.168.1.11:8791/opendmtq/sso/callback/keycloak")
        self.assertEqual(providers.return_state(p, now), {"now": now, "registered": "http://192.168.1.10:8791/opendmtq/sso/callback/keycloak",
                                                          "moved": True, "fits": True})
        providers.note_return(self.lite, p.id, now)
        self.assertFalse(providers.return_state(providers.one(self.lite, p.id), now)["moved"])
        google = presets.fill("google", {"client_id": "c"})
        self.assertEqual([providers.return_state(google, u)["fits"] for u in
                          (now, "https://dmtq.example.com/x", "http://localhost:8791/x", "http://127.0.0.1:8791/x")], [False, True, True, False])
        self.assertFalse(providers.return_state(google, now)["moved"])

    def test_each_service_has_a_return_address_of_its_own(self):
        # SSO-026: named after its preset, the second one with a number, known before it is added; its own whatever is changed of
        # it, and free again once it is removed.
        for d in self.each():
            self.assertEqual(providers.free_key(d, "keycloak"), "keycloak")
            p, q = providers.add(d, OIDC), providers.add(d, {**OIDC, "name": "School"})
            self.assertEqual((p.key, q.key, p.public(d)["key"], providers.free_key(d, "keycloak"), providers.free_key(d, "google")),
                             ("keycloak", "keycloak-2", "keycloak", "keycloak-3", "google"))
            self.assertEqual(providers.add(d, LDAP).key, "", "nobody is sent back from a directory")
            bad = lambda key: why_of(providers.add, d, {**OIDC, "name": "Third", "key": key})
            self.assertEqual({bad(key) for key in ("keycloak", "Keycloak", "a/b", "../check", "a" * 41, "-a", 5, ["a"])}, {"bad_fields"})
            self.assertEqual(providers.add(d, {**OIDC, "name": "Third", "key": "our-office"}).key, "our-office")
            self.assertEqual(providers.change(d, p.id, {"name": "Head office", "settings": {"client_id": "x"}}).key, "keycloak")
            self.assertEqual(why_of(providers.change, d, p.id, {"key": "other"}), "bad_fields")
            providers.remove(d, p.id)
            self.assertEqual(providers.add(d, OIDC).key, "keycloak")

    def test_a_setting_of_a_later_release_has_its_default(self):
        # SSO-027: a row kept before a setting came, or written by hand, reads as a whole provider.
        for d in self.each():
            d.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
                      "made_at, changed_at) VALUES ('p1', 'ldap', 'Old', 1, 0, 'not json', '{\"urls\":[\"ldaps://x\"]}', '[]', 1, '{}', 1, 1)")
            p = providers.one(d, "p1")
            self.assertEqual((p.doors, p.sealed, p.rules, p.settings["filter"], p.settings["urls"]),
                             ([], {}, presets.RULES, "(uid={login})", ["ldaps://x"]))


class Flows(FreshDatabases):
    """SSO-030, SSO-031: a sign-in under way."""

    def test_taken_once_in_the_browser_that_began_it(self):
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                mark = flows.new_mark()
                self.assertRegex(mark, flows.MARK)
                f = flows.begin(d, "p1", "launcher", BASE + handoff.CALLBACK, {"port": 50123, "challenge": "c"}, mark)
                # Nothing that finds it is in the row: the state by its hash alone, with the browser's mark.
                self.assertNotIn(f.state, json.dumps([tuple(r) for r in d.rows("SELECT * FROM SignInFlow")]))
                self.assertEqual(len({f.state, f.nonce, f.verifier}), 3)
                self.assertTrue(43 <= len(f.verifier) <= 128)
                # Another browser (the address of a finished sign-in sent to someone), a changed state, none at all.
                for state, m in ((f.state, flows.new_mark()), (f.state[:-1], mark), (f.state, ""), ("", mark)):
                    self.assertEqual(why_of(flows.take, d, state, m), "ran_out")
                back = flows.take(d, f.state, mark)
                self.assertEqual((back.provider, back.door, back.nonce, back.verifier, back.return_url, back.carry),
                                 ("p1", "launcher", f.nonce, f.verifier, BASE + handoff.CALLBACK, {"port": 50123, "challenge": "c"}))
                self.assertEqual(why_of(flows.take, d, f.state, mark), "ran_out")

    def test_the_challenge_is_the_standards(self):
        # RFC 7636's own example.
        self.assertEqual(flows.challenge_of("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")

    def test_ten_minutes(self):
        # SSO-031: one that ran out is none, and goes when the next begins.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                f = flows.begin(d, "p1", "site", "u", {}, "m")
                now = time.time()
                with mock.patch.object(flows.time, "time", return_value=now + flows.LIFE + 2):
                    flows.begin(d, "p1", "site", "u", {}, "m")
                    self.assertEqual(d.value("SELECT COUNT(*) FROM SignInFlow"), 1)
                    self.assertEqual(why_of(flows.take, d, f.state, "m"), "ran_out")
                f = flows.begin(d, "p1", "site", "u", {}, "m")
                with mock.patch.object(flows.time, "time", return_value=now + flows.LIFE + 2):
                    self.assertEqual(why_of(flows.take, d, f.state, "m"), "ran_out")


class Records(FreshDatabases):
    """SSO-032, SSO-033: the record of sign-ins and the links."""

    def test_what_came_of_each(self):
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                d.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
                          "made_at, changed_at) VALUES ('p1', 'oidc', 'Office', 1, 0, '[]', '{}', '{}', 1, '{}', 1, 1)")
                events.note(d, "p1", "site", "wrong", "nobody", who="sena", address="192.168.1.20")
                p = providers.one(d, "p1")
                # A wrong password is no failure of the provider's.
                self.assertEqual((p.ok_at, p.fail_at, p.fail_why), (None, None, None))
                events.note(d, "p1", "admin", "down", "timeout", values={"address": "id.example.com:443", "seconds": 5, "login": "typed"})
                p = providers.one(d, "p1")
                self.assertTrue(p.fail_at and not p.ok_at)
                # What the reason's words take, without what anyone typed.
                self.assertEqual((p.fail_why, p.fail_values), ("timeout", {"address": "id.example.com:443", "seconds": 5}))
                self.assertEqual(p.public(d)["fail_values"], p.fail_values)
                events.note(d, "p1", "launcher", "ok", who="sena", account="sena")
                self.assertEqual([e["values"] for e in events.listed(d, "p1")], [{}, p.fail_values, {}])
                p = providers.one(d, "p1")
                self.assertEqual((bool(p.ok_at), p.fail_at), (True, None))
                events.note(d, "p1", "site", "down", "tls_name", values={"host": "h", "names": "x" * 5000})
                self.assertEqual(len(providers.one(d, "p1").fail_values["names"]), events.VALUE_MOST)
                d.execute("DELETE FROM SignInEvent WHERE why = 'tls_name'")
                self.assertEqual([(e["door"], e["outcome"], e["why"], e["who"], e["account"], e["address"]) for e in events.listed(d, "p1")],
                                 [("launcher", "ok", "", "sena", "sena", ""), ("admin", "down", "timeout", "", "", ""),
                                  ("site", "wrong", "nobody", "sena", "", "192.168.1.20")])
                self.assertEqual(len(events.listed(d, "p1", most=2)), 2)
                with self.assertRaises(ValueError):
                    events.note(d, "p1", "site", "maybe")
                # A trouble has the time it began, whatever it is called later.
                d.execute("UPDATE IdentityProvider SET fail_at = fail_at - 600")
                began = providers.one(d, "p1").fail_at
                events.note(d, "p1", "site", "down", "no_answer", values={"address": "dc:636"})
                p = providers.one(d, "p1")
                self.assertEqual((p.fail_at, p.fail_why, p.fail_values), (began, "no_answer", {"address": "dc:636"}))
                # It ends with any answer, also one that says no; a login that nobody asked it for is none.
                events.note(d, "p1", "site", "wrong", "person_stopped", who="sena")
                self.assertEqual(providers.one(d, "p1").fail_at, began)
                for outcome, why in (("wrong", "password_wrong"), ("wrong", "nobody"), ("off", "person_off"), ("not_allowed", "rules_refuse"), ("ok", "")):
                    events.note(d, "p1", "site", "down", "timeout")
                    self.assertEqual(providers.one(d, "p1").fail_why, "timeout")
                    events.note(d, "p1", "site", outcome, why, who="sena")
                    p = providers.one(d, "p1")
                    self.assertEqual((p.fail_at, p.fail_why, p.fail_values), (None, None, {}), why)
                # A rule's group that is gone stops everyone whose password is right: a wrong one says nothing of it.
                events.note(d, "p1", "site", "down", "group_unknown", values={"group": "players"})
                events.note(d, "p1", "site", "wrong", "password_wrong", who="sena")
                self.assertEqual(providers.one(d, "p1").fail_why, "group_unknown")
                events.note(d, "p1", "site", "not_allowed", "rules_refuse", who="sena")
                self.assertEqual(providers.one(d, "p1").fail_why, None)
                self.assertIn(("refused", "person_stopped", "sena"), [(e["outcome"], e["why"], e["who"]) for e in events.listed(d, "p1")])

    def test_whose_each_account_is(self):
        # SSO-033: an account has one person at a provider and a person one account; another provider's is another; the
        # account's ID in any letter case.
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                for pid in ("p1", "p2"):
                    d.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
                              "made_at, changed_at) VALUES (?, 'oidc', ?, 1, 0, '[]', '{}', '{}', 1, '{}', 1, 1)", (pid, pid))
                d.execute("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Sena', 'x', 0, 1), ('bob', 'x', 0, 1)")
                links.link(d, "p1", "s1", "sena", "sena@example.com")
                links.link(d, "p2", "s1", "SENA")
                self.assertEqual((links.account_of(d, "p1", "s1"), links.account_of(d, "p2", "s1"), links.account_of(d, "p1", "S1")),
                                 ("Sena", "Sena", None))
                self.assertEqual(sorted(x["provider"] for x in links.of_account(d, "sena")), ["p1", "p2"])
                self.assertEqual(links.by_account(d), {"sena": [{"provider": "p1", "name": "sena@example.com"}, {"provider": "p2", "name": ""}]})
                # The same person to another account, or another person to that account: not before the link that is there is
                # taken away. The same link again is none of these.
                links.link(d, "p1", "s1", "sena", "sena@example.com")
                links.link(d, "p1", "s2", "bob")
                self.assertEqual((why_of(links.link, d, "p1", "s1", "bob"), why_of(links.link, d, "p1", "s3", "SENA")), ("person_linked", "account_linked"))
                self.assertEqual((links.account_of(d, "p1", "s1"), links.account_of(d, "p1", "s2"), links.count(d, "p1")), ("Sena", "bob", 2))
                links.unlink(d, "p1", "sena")
                self.assertEqual((links.account_of(d, "p1", "s1"), links.count(d, "p1")), (None, 1))
                # The owner's ID, and an account that another has the ID of by now.
                self.assertEqual((why_of(links.link, d, "p1", "s1", "sena", owner="SENA"), why_of(links.link, d, "p1", "s1", "sena", since=2)),
                                 ("owners_id", "no_account"))
                # A link whose account is gone holds nobody.
                d.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES ('p1', 's1', 'gone', '', 1)")
                links.link(d, "p1", "s1", "sena", since=1)
                self.assertEqual(links.account_of(d, "p1", "s1"), "Sena")
                links.seen(d, "p1", "s2", "Bob B.")
                self.assertEqual([(x["name"], bool(x["last_at"])) for x in links.of_account(d, "bob")], [("Bob B.", True)])
                self.assertEqual((why_of(links.link, d, "p1", "s3", "nobody"), why_of(links.link, d, "p9", "s3", "bob")), ("no_account", "provider_gone"))
                self.assertEqual((links.unlink(d, "p1", "BOB"), links.unlink(d, "p1", "bob")), (True, False))


class Mapping(unittest.TestCase):
    """SSO-040 to SSO-042: a person and what the rules make of them."""

    def test_the_groups_a_rule_means(self):
        # SSO-040: a group's whole name, its path (a top one's with its first slash or without), its place in a directory in any
        # spelling; never another branch's group of the same name.
        for wanted, group, fits in (
                ("admins", "admins", True), ("admins", "/admins", True), ("admins", "/staff/admins", False), ("/staff/admins", "/staff/admins", True),
                ("/staff/admins", "/guests/admins", False), ("staff", "/staff/admins", False), ("Admins", "/staff/admins", False),
                ("admins", "cn=Admins,ou=groups,dc=example,dc=com", False), ("ou=groups", "cn=admins,ou=groups,dc=example,dc=com", False),
                ("CN=admins, OU=groups,DC=example,DC=com", "cn=Admins,ou=groups,dc=example,dc=com", True),
                ("cn=admins,ou=guests,dc=example,dc=com", "cn=admins,ou=groups,dc=example,dc=com", False),
                ("cn=Admins\\, all,dc=example,dc=com", "CN=Admins\\, All, DC=example,DC=com", True), ("groups", "cn=admins,ou=groups,dc=example,dc=com", False),
                ("5f1c0000-0000-0000-0000-000000000000", "5f1c0000-0000-0000-0000-000000000000", True)):
            self.assertEqual(mapping.group_fits(wanted, group), fits, (wanted, group))

    def test_the_first_rule_that_fits(self):
        # SSO-041: in their order, the default for everyone else; a claim alone, in a list, in an object, named by an address.
        settings = presets.fill("keycloak", {"address": "id.example.com", "realm": "main"})
        sena = mapping.oidc_person(settings, {"sub": "s1", "preferred_username": "sena", "email": "sena@example.com", "name": "Sena K.",
                                              "groups": ["/admins", "players"], "realm_access": {"roles": ["dj", "mod"]},
                                              "https://example.com/level": 7, "verified": True})
        self.assertEqual((sena.subject, sena.login, sena.name, sena.email, sena.who), ("s1", "sena", "Sena K.", "sena@example.com", "sena"))
        rules = lambda *r, default="refuse": {"rules": list(r), "default": default}
        admin, player = {"group": "admins", "role": "admin"}, {"group": "players", "role": "player"}
        self.assertEqual(mapping.role_of(rules(admin, player), sena), "admin")
        self.assertEqual(mapping.role_of(rules(player, admin), sena), "player")
        self.assertEqual(mapping.role_of(rules({"group": "banned", "role": "refuse"}), sena), "refuse")
        self.assertEqual(mapping.role_of(presets.RULES, sena), "player")
        for claim, has, fits in (("realm_access.roles", "mod", True), ("realm_access.roles", "admin", False), ("realm_access", "roles", False),
                                 ("https://example.com/level", "7", True), ("verified", "true", True), ("none", "x", False)):
            self.assertEqual(mapping.role_of(rules({"claim": claim, "has": has, "role": "admin"}), sena), "admin" if fits else "refuse", claim)
        # Someone in no group: Keycloak leaves the claim out.
        self.assertEqual(mapping.oidc_person(settings, {"sub": "s2"}).groups, [])
        # Zitadel's roles are an object's names, each with the organizations that gave it; a whole claim of a name with colons.
        roles = "urn:zitadel:iam:org:project:roles"
        given = {"sub": "402332522966460938", roles: {"players": {"402332417286842890": "example.zitadel.example.test"},
                                                      "regulars": {"402332417286842890": "example.zitadel.example.test"}, "opendmtq-admins": {}}}
        self.assertEqual(mapping.oidc_person({**settings, "claim_groups": roles}, given).groups, ["players", "regulars"])
        self.assertEqual((mapping.rules_give_admin(rules(admin)), mapping.rules_give_admin(rules(player))), (True, False))

    def test_a_new_accounts_id(self):
        # SSO-042: kept to what an ID may be, never one that is taken, whatever the person is called.
        for login, email, name, made in (("sena@example.com", "", "", "sena"), ("EXAMPLE\\sena", "", "", "sena"), ("김하늘", "haneul@example.com", "", "haneul"),
                                         ("김하늘", "", "김하늘", "player"), ("jk", "", "", "player-jk"), ("sena kim", "", "", "sena-kim"),
                                         ("a-very-long-login-name-indeed", "", "", "a-very-long-login-na"), (".sena.", "", "", "sena"), ("", "", "", "player")):
            person = mapping.Person("s", login, name, email)
            self.assertEqual(mapping.id_base(person), made, login)
            self.assertRegex(mapping.id_base(person), r"\A[A-Za-z0-9._-]{3,20}\Z")
        taken = {"sena", "sena-2", "a-very-long-login-na"}
        self.assertEqual(mapping.free_id("sena", taken.__contains__), "sena-3")
        self.assertEqual(mapping.free_id("a-very-long-login-na", taken.__contains__), "a-very-long-login-2")
        self.assertEqual(why_of(mapping.free_id, "sena", lambda _: True), "no_free_id")
        self.assertTrue(mapping.is_external(mapping.external_pass()))
        self.assertNotEqual(mapping.external_pass(), mapping.external_pass())
        self.assertFalse(mapping.is_external("pbkdf2_sha256$120000$ab$cd"))


class Words(unittest.TestCase):
    """SSO-050, SSO-051: a test's answer and its words."""

    def test_where_a_test_stopped(self):
        # SSO-050: each step before it passed, that one says why, the rest were not reached.
        got = trial.answer("oidc", {"reach": {"fact": "ms", "ms": 12}, "tls": {"fact": "tls", "version": "TLSv1.3", "subject": "id.example.com"}},
                           SignInError("issuer_differs", given="https://id.example.com", named="https://id.example.com/"))
        self.assertFalse(got["ok"])
        self.assertEqual([(s["key"], s["state"], s["why"]) for s in got["steps"]],
                         [("reach", "ok", ""), ("tls", "ok", ""), ("document", "bad", "issuer_differs"), ("keys", "skip", ""), ("client", "skip", ""),
                          ("return", "skip", ""), ("person", "skip", "")])
        say = lambda key, **values: strings.text("en", key, **values)
        shown = [trial.words(say, s, name="Office") for s in got["steps"]]
        self.assertEqual(shown[0], {"key": "reach", "state": "ok", "label": "Reaches it", "note": "12 ms", "fix": ""})
        self.assertEqual(shown[2]["note"], "it calls itself https://id.example.com/, and not https://id.example.com")
        self.assertIn("letter for letter", shown[2]["fix"])
        done = trial.answer("oidc", {k: {} for k, _ in trial.STEPS["oidc"][:-1]} | {"person": {"state": "ask", "fact": "try"}})
        self.assertEqual((done["ok"], done["steps"][-1]["state"]), (True, "ask"))
        # A reason no step names (this server's own database) is said where the test was.
        self.assertEqual([s["state"] for s in trial.answer("ldap", {"reach": {}}, SignInError("database"))["steps"]][:3], ["ok", "bad", "skip"])

    def test_every_reason_stops_somewhere_and_reads(self):
        # SSO-051: in both languages, with no value left out of its words, and none of them an ending of the sentence before.
        for kind, steps in trial.STEPS.items():
            for key, whys in steps:
                self.assertEqual(set(whys) - set(errors.WHYS), set(), f"{kind} {key}")
        self.assertEqual(set(errors.PERSONS) - set(errors.WHYS), set())
        for lang in ("en", "ko"):
            say = lambda key, _lang=lang, **values: strings.text(_lang, key, **values)
            for why, (outcome, values) in errors.WHYS.items():
                self.assertIn(outcome, errors.OUTCOMES)
                line = trial.words(say, trial.step("reach", "bad", why, **{v: "X1" for v in values}), name="Office")
                self.assertNotIn("sso.", line["note"] + line["fix"], why)
                self.assertNotIn("{", line["note"] + line["fix"], why)
                # A value that is not known leaves no mark of itself.
                self.assertNotIn("{", trial.why_words(say, why), why)
        self.assertIn("gibberish", trial.why_words(lambda k, **v: strings.text("en", k, **v), "gibberish"))


class Handed(FreshDatabases):
    """SSO-052: what is handed on once, and a dump of a provider as the pages keep one."""

    def test_the_launchers_code_is_kept_by_its_hash_for_a_minute(self):
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                code = handoff.launcher_code(d, "sena", "p1", "a-challenge")
                row = d.row("SELECT token_hash, kind, value, expires FROM ShownOnce")
                self.assertEqual((row[0], row[1], json.loads(row[2])), (shared.token_hash(code), "sso_launcher",
                                                                       {"account": "sena", "provider": "p1", "challenge": "a-challenge"}))
                self.assertLessEqual(row[3], time.time() + 61)
                self.assertIsNone(handoff.opened(d, code))
                self.assertEqual(shared.take_once(d, handoff.CODE_KIND, code)["account"], "sena")
                self.assertIsNone(shared.take_once(d, handoff.CODE_KIND, code))

    def test_a_dump_shows_no_provider_secret(self):
        if not HAVE:
            self.skipTest("needs the cryptography library (the tools image has it)")
        import io
        for d in self.dbs:
            with self.subTest(dialect=d.dialect):
                p = providers.add(d, OIDC)
                out = io.StringIO()
                move.dump(d, out)
                self.assertIn('"Office"', out.getvalue())
                self.assertNotIn(p.sealed["client_secret"], out.getvalue())


if __name__ == "__main__":
    unittest.main()
