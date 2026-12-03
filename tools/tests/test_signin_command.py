"""The sign-in services from a terminal (cli/opendmtq_cli/signin.py, signin/command.py): every command of both command lines as it is
typed, on a server's own database, with what it says. What would be asked of a service is answered here; the real ones are
tests/signin/run.sh's."""

import argparse
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from opendmtq_tools.data import db as data_db
from opendmtq_tools.data import schema as data_schema
from opendmtq_tools.data import settings as data_settings
from opendmtq_tools.signin import ldap, links, owner, presets, providers, trial
from opendmtq_tools.signin.errors import SignInError
from opendmtq_tools.signin.mapping import Person

from . import made_directory

# The command line's modules, beside the tools in the repository (the tools container has them mounted so).
CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "cli")
if CLI not in sys.path:
    sys.path.append(CLI)
from opendmtq_cli import db, signin  # noqa: E402  (after the path above)

HAVE = importlib.util.find_spec("cryptography") is not None
SECRET, PASSWORD = "kq7Yb1vTz0wPn4", "Summer-rain-42"


class Place(db.Place):
    """A host install in a temporary folder, whose server does not run."""

    def __init__(self, root):
        self.root, self.out, self.env = root, [], {"PUBLIC_HOST": "play.example.com:8791"}

    def values(self):
        return dict(self.env)

    def environ(self):
        return {"OPENDMTQ_DB": os.path.join(self.root, "dmtq.db3"), "OPENDMTQ_ROOT": self.root}

    def fetch(self, path, token=None):
        return 0, ""

    def ok(self, msg):
        self.out.append("ok " + msg)

    def warn(self, msg):
        self.out.append("note " + msg)

    def say(self, msg=""):
        self.out.append(msg)

    def rows(self, pairs):
        self.out += [f"{label}: {value[0] if isinstance(value, tuple) else value}" for label, value in pairs]

    def die(self, msg):
        self.out.append("error " + msg)
        raise SystemExit(1)


def found(con, provider, login, until=None):
    """A directory with one person."""
    if login != "sena":
        raise SignInError("nobody", login=login)
    return Person("id-sena", "sena", "Sena Kim", "", ["players"])


# Why a test stops where a case gives it a reason: a signin/errors.py SignInError, None for a test that passes.
STOPS = []


def tried(con, kind, fields, old=None, return_url="", login="", password=""):
    """A test that stops at a wrong secret, at STOPS' reason, or at nothing."""
    bad = {k: v for k, v in providers.check_fields(kind, fields, old).items() if k.startswith(("settings", "secrets", "rules"))}
    if bad:
        raise trial.BadFields(bad)
    if kind == "oidc" and (fields.get("secrets") or {}).get("client_secret") == "wrong":
        return trial.answer(kind, {"reach": {"fact": "ms", "ms": 12}}, SignInError("client_wrong", client="opendmtq"))
    if STOPS:
        return trial.answer(kind, {}, STOPS[-1])
    person = {"login": login, "name": "Sena Kim", "email": "", "groups": ["players"]} if login else None
    return trial.answer(kind, {"reach": {"fact": "ms", "ms": 12}, **({"return": {"fact": "return", "return_url": return_url}} if kind == "oidc" else {})},
                        None, {"person": person})


@unittest.skipUnless(HAVE, "the sign-in libraries are not installed here")
class Commands(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.place = Place(folder.name)
        schema = data_schema.Schema.load()
        con = sqlite3.connect(self.place.environ()["OPENDMTQ_DB"])
        for statement in schema.create("sqlite"):
            con.execute(statement)
        con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, '0.13.0', 1, 'test')", (schema.version,))
        for name in ("minseo", "haneul"):
            con.execute("INSERT INTO SiteUser (name, pass, created_at) VALUES (?, 'x', 100)", (name,))
        con.commit()
        con.close()
        self.secret, self.password = os.path.join(folder.name, "client"), os.path.join(folder.name, "account")
        for path, text in ((self.secret, SECRET), (self.password, PASSWORD)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text + "\n")
        for patch in (mock.patch.object(ldap, "find", found), mock.patch.object(trial, "run", tried)):
            patch.start()
            self.addCleanup(patch.stop)

    def con(self):
        """The server's database."""
        con = data_db.Database.connect(data_settings.parse_env(self.place.environ()).for_tool(), "cli", timed=False)
        self.addCleanup(con.close)
        return con

    def run_it(self, *argv):
        """A command as it is typed after ./opendmtq: (its exit status, what it said)."""
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        signin.add_commands(sub, lambda name, args: signin.dispatch(signin.SignIn(self.place, db.InProcess()), name, args))
        self.place.out = []
        # Nobody at a terminal, as in a script.
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            args = parser.parse_args(["signin", *argv])
            try:
                status = args.fn(args)
            except SystemExit as e:
                status = e.code
        said = "\n".join(self.place.out)
        # No command ever says a secret.
        self.assertNotIn(SECRET, said)
        self.assertNotIn(PASSWORD, said)
        return status, said

    def keycloak(self, *more):
        """The service most cases begin with."""
        return self.run_it("add", "keycloak", "--address", "https://id.example.com", "--realm", "studio", "--client-id", "opendmtq",
                           "--client-secret-file", self.secret, *more)

    def directory(self, *more):
        return self.run_it("add", "ad", "--address", "dc1.corp.example", "--bind-dn", "dmtq@corp.example", "--bind-password-file", self.password, *more)

    def test_the_services_to_choose_from(self):
        self.assertEqual(self.run_it(), (0, "People sign in with this server's accounts alone."))
        status, said = self.run_it("presets")
        self.assertEqual(status, 0)
        for p in presets.PRESETS:
            self.assertIn(f"{p['id']}: {p['name']}", said)
        self.assertIn("Redirect address: http://play.example.com:8791/opendmtq/sso/callback/keycloak", said)
        # Over plain HTTP two of them take no such address, which is said where the address is.
        self.assertEqual(said.count("localhost"), 2)
        self.assertIn("Asks: --address, --realm", said)

    def test_one_is_tested_added_and_listed(self):
        status, said = self.keycloak("--group", "players", "--admin-group", "ops", "--doors", "site", "admin")
        self.assertEqual(status, 0, said)
        # What to register there first, then each step, then that it is in use.
        self.assertLess(said.index("Redirect address: http://play.example.com:8791/opendmtq/sso/callback/keycloak"), said.index("12 ms"))
        self.assertIn("ok People can now sign in with Keycloak.", said)
        status, said = self.run_it("list", "keycloak")
        for line in ("Keycloak: In use", "Service: Keycloak, https://id.example.com/realms/studio", "Where it signs in: Players' site, Admin pages",
                     "Who can sign in: Members of players", "Admin rights: Members of ops", "--client-id: opendmtq", "--client-secret: kept", "Linked accounts: 0"):
            self.assertIn(line, said.split("\n"))
        # A second one has a name and an address of its own.
        self.assertEqual(self.keycloak("--off")[0], 0)
        status, said = self.run_it("list")
        self.assertIn("Keycloak 2: Not finished", said)
        self.assertIn("/opendmtq/sso/callback/keycloak-2", said)
        # In the record of changes, by the command that made them.
        self.assertEqual([tuple(r) for r in self.con().execute("SELECT what, target, who FROM AuditLog ORDER BY id").fetchall()],
                         [("signin_page:add", "Keycloak", "./opendmtq"), ("signin_page:add", "Keycloak 2", "./opendmtq")])

    def test_one_whose_test_stops_is_not_added(self):
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write("wrong\n")
        status, said = self.keycloak()
        self.assertEqual(status, 1)
        self.assertIn("note Client ID and secret: ", said)
        self.assertTrue(said.endswith("error Nothing was added."), said)
        self.assertEqual(self.run_it("list")[1], "People sign in with this server's accounts alone.")
        # Kept all the same where the owner says so, and nothing kept where only the test is asked for.
        self.assertEqual(self.keycloak("--no-test")[0], 0)
        self.assertEqual(self.directory("--only-test", "--login", "sena")[0], 0)
        self.assertEqual([p.name for p in providers.listed(self.con())], ["Keycloak"])

    def test_what_is_not_right_is_said_by_its_option(self):
        status, said = self.run_it("add", "keycloak", "--address", "http://id.example.com", "--realm", "studio", "--client-id", "x", "--client-secret-file", self.secret)
        self.assertEqual(status, 1)
        self.assertIn("error --address: An address on the internet starts with https://.\nNothing was changed.", said)
        self.assertIn("error cannot read ", self.run_it("add", "keycloak", "--client-secret-file", os.path.join(self.place.root, "none"))[1])
        self.assertIn("There is no sign-in service named Okta.", self.run_it("test", "Okta")[1])
        # A directory's option for another kind of service (before: "That is not one of the choices.").
        self.assertIn("error --bind-dn: This kind of service has no such setting.\n", self.run_it("add", "keycloak", "--address", "https://id.example.com", "--realm", "studio",
                                                                                                "--client-id", "x", "--client-secret-file", self.secret, "--bind-dn", "x")[1])

    def test_a_library_an_older_install_has_not_yet(self):
        # With no test before it too, with what installs it (before: what is missing alone).
        with mock.patch.object(providers.secrets, "_library", side_effect=SignInError("no_library", library="cryptography")):
            status, said = self.keycloak("--no-test")
        self.assertEqual((status, said.splitlines()[-1]), (1, "error The server PC has no cryptography. The installer, run again, installs it."))

    def test_a_terminal_is_asked_for_what_was_left_out(self):
        answers = iter(["https://id.example.com", "studio", "opendmtq"])
        asked = []
        terminal = mock.Mock(isatty=lambda: True)
        command = signin.SignIn(self.place, db.InProcess())
        with mock.patch.object(sys, "stdin", terminal), mock.patch("builtins.input", lambda prompt: asked.append(prompt) or next(answers)), \
                mock.patch("getpass.getpass", lambda prompt: asked.append(prompt) or SECRET):
            parser = argparse.ArgumentParser()
            signin.add_commands(parser.add_subparsers(), lambda name, args: signin.dispatch(command, name, args))
            args = parser.parse_args(["signin", "add", "keycloak"])
            self.assertEqual(args.fn(args), 0)
        self.assertEqual(asked, ["Keycloak address (such as https://id.example.com): ", "Realm (such as main): ", "Client ID: ", "Client secret: "])
        self.assertEqual(providers.listed(self.con())[0].settings["issuer"], "https://id.example.com/realms/studio")

    def test_changes(self):
        self.keycloak()
        # The people alone: no test, and the rest as it was.
        status, said = self.run_it("change", "Keycloak", "--who", "linked", "--doors", "launcher", "--name", "Studio")
        self.assertEqual((status, said), (0, "ok Studio is changed."))
        one = owner.given_of(providers.listed(self.con())[0])
        self.assertEqual((one["who"], one["doors"], one["client_id"]), ("linked", ["launcher"], "opendmtq"))
        self.assertEqual(self.run_it("change", "Studio")[0], 1)
        # A directory's number of wrong passwords, and one that is none.
        self.directory()
        self.assertEqual(self.run_it("change", "Active Directory", "--tries", "3", "--no-test"), (0, "ok Active Directory is changed."))
        self.assertEqual(providers.listed(self.con())[-1].settings["tries"], 3)
        self.assertIn("--tries: ", self.run_it("change", "Active Directory", "--tries", "30", "--no-test")[1])
        # Another address: its secret again, and then whose the linked accounts are.
        con = self.con()
        links.link(con, providers.listed(con)[0].id, "id-minseo", "minseo", "minseo")
        away = ("change", "Studio", "--address", "https://id.example.net")
        self.assertIn("--client-secret-file: ", self.run_it(*away)[1])
        status, said = self.run_it(*away, "--client-secret-file", self.secret)
        self.assertEqual(status, 1)
        self.assertIn("error 1 account is linked to its people", said)
        self.assertEqual(providers.listed(self.con())[0].settings["issuer"], "https://id.example.com/realms/studio")
        self.assertEqual(self.run_it(*away, "--client-secret-file", self.secret, "--links", "keep")[0], 0)
        self.assertIn("Linked accounts: 1", self.run_it("list")[1])
        status, said = self.run_it("change", "Studio", "--address", "https://id2.example.net", "--client-secret-file", self.secret, "--links", "drop")
        self.assertEqual((status, said.split("\n")[-1]), (0, "ok Studio is changed. Accounts that are not linked to it any more: 1."))

    @unittest.skipUnless(providers.library("ldap"), "needs ldap3 (the tools image has it)")
    def test_a_group_several_have_the_name_of(self):
        # SSO-124: a directory that is asked over LDAP.
        with made_directory.Directory() as there:
            there.passwords[made_directory.READER] = PASSWORD
            ca = os.path.join(self.place.root, "ca.pem")
            with open(ca, "w", encoding="ascii") as f:
                f.write(there.ca)
            players, school = there.group("players"), there.group("players", "ou=school,dc=example,dc=test")
            books = ("add", "openldap", "--name", "Books", "--address", there.url, "--base", "ou=people,dc=example,dc=test", "--bind-dn", made_directory.READER,
                     "--bind-password-file", self.password, "--ca", ca)
            self.assertEqual(self.run_it(*books, "--group", "nobodys")[1].split("\n", 1)[1],
                             "error --group: The directory has no group named nobodys.\nNothing was changed.")
            self.assertEqual(self.run_it(*books, "--group", "players")[1].split("\n", 1)[1],
                             f"error --group: The directory has several groups named players. Choose one.\n  {players}\n  {school}\nNothing was changed.")
            self.assertEqual(self.run_it(*books, "--group", school)[0], 0)
            self.assertIn(f"Who can sign in: Members of players\n: {school}\nAdmin rights:", self.run_it("list", "Books")[1])

    def test_turned_off_and_on_ordered_and_removed(self):
        self.keycloak()
        self.directory()
        self.assertEqual(self.run_it("off", "Keycloak"), (0, "ok Sign-in with Keycloak is off."))
        self.assertEqual(self.run_it("off", "Keycloak"), (1, "error Keycloak is off already."))
        self.assertEqual(self.run_it("on", "keycloak"), (0, "ok People can now sign in with Keycloak."))
        self.assertEqual(self.run_it("order", "active directory"), (0, "1: Active Directory\n2: Keycloak"))
        con = self.con()
        links.link(con, next(p.id for p in providers.listed(con) if p.name == "Keycloak"), "id-minseo", "minseo", "minseo")
        # Without a terminal the question is said, and answered by --yes.
        status, said = self.run_it("remove", "Keycloak")
        self.assertEqual(status, 1)
        self.assertIn("1 account is linked to it and will stay", said)
        self.assertEqual(self.run_it("remove", "Keycloak", "--yes"), (0, "ok Keycloak is removed."))
        self.assertEqual([p.name for p in providers.listed(self.con())], ["Active Directory"])

    def test_tested_tried_and_linked(self):
        self.keycloak()
        self.directory()
        status, said = self.run_it("test", "Active Directory", "--login", "sena")
        self.assertEqual(status, 0)
        self.assertIn("ok sena (Sena Kim): players", said)
        status, said = self.run_it("try", "Keycloak")
        self.assertRegex(said, r"^Open once: http://play\.example\.com:8791/opendmtq/sso/open#[\w-]{20,}\nUntil: ")
        self.assertIn("has no sign-in page of its own", self.run_it("try", "Active Directory")[1])
        # A directory's person at once, with their ID there; elsewhere an address for the person.
        self.assertIn("--login says who the account is there", self.run_it("link", "minseo", "Active Directory")[1])
        self.assertEqual(self.run_it("link", "MINSEO", "Active Directory", "--login", "sena"), (0, "ok minseo is linked to sena of Active Directory."))
        self.assertEqual(self.run_it("link", "haneul", "Active Directory", "--login", "sena"), (1, "error sena signs in to the account minseo already."))
        self.assertRegex(self.run_it("link", "haneul", "Keycloak")[1], r"^For haneul: http://play\.example\.com:8791/opendmtq/sso/open#[\w-]{20,}\nOpens once, until: ")
        self.assertEqual(self.run_it("unlink", "minseo", "Active Directory"), (0, "ok minseo is no longer linked to Active Directory."))
        self.assertEqual(self.run_it("unlink", "minseo", "Active Directory")[0], 1)
        # An account that never was, and the owner's own, which is in no table of accounts (before: "any more", for both).
        self.assertEqual(self.run_it("link", "nobody", "Keycloak"), (1, "error There is no account named nobody."))
        with sqlite3.connect(os.path.join(self.place.root, "dmtq.db3")) as con:
            con.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('owner', ?, 1)", (json.dumps({"name": "Admin", "pass": "x"}),))
        self.assertEqual(self.run_it("link", "admin", "Keycloak"), (1, "error Admin is the owner's ID. It signs in with its own password, and is linked to no service."))

    def test_what_makes_a_step_pass_is_said_by_this_commands_options(self):
        self.keycloak()
        self.directory()
        self.addCleanup(STOPS.clear)
        for service, why, values, fix in (
                ("Keycloak", "tls_authority", {"host": "id.example.com"}, "--ca FILE gives that authority's certificate."),
                ("Keycloak", "client_cert_needed", {}, "--client-cert FILE and --client-key FILE give the client certificate and its key."),
                ("Keycloak", "secret_unreadable", {}, "--client-secret-file FILE (- to type it) gives it again."),
                ("Active Directory", "secret_missing", {}, "--bind-password-file FILE (- to type it) gives it."),
                ("Active Directory", "rules_refuse", {"login": "sena"}, "--who, --group and --domain say who can sign in."),
                ("Active Directory", "no_account", {"login": "sena"}, './opendmtq signin link ACCOUNT "Active Directory" links one; --who all has')):
            STOPS.append(SignInError(why, **values))
            status, said = self.run_it("test", service)
            self.assertEqual(status, 1, said)
            self.assertIn(fix, said)
        # Whatever stops a test, its line names no step or button of the web pages, which are not here.
        for why in trial.FIXES:
            STOPS.append(SignInError(why))
            for service in ("Keycloak", "Active Directory"):
                self.assertNotRegex(self.run_it("test", service)[1], r"(?i)certificates step|under Change|under People|tile|Accounts page|Sign-in page|left empty|\{")

    def test_the_servers_address_changed(self):
        # What a command that changes the address says at its end: the new address to register at each service.
        self.run_it()
        self.place.out = []
        signin.SignIn(self.place, db.InProcess()).moved("game.example.net:9000")
        self.assertEqual(self.place.out, [])
        self.keycloak()
        self.directory()
        self.run_it("add", "google", "--client-id", "x", "--client-secret-file", self.secret, "--off")

        def moved(host):
            self.place.out = []
            signin.SignIn(self.place, db.InProcess()).moved(host)
            return self.place.out
        callback = "http://game.example.net:9000/opendmtq/sso/callback/"
        self.assertEqual(moved("game.example.net:9000"), [
            "", "note The redirect address of each sign-in service changes with it. Once the new one is registered there, people can sign in with it again:",
            f"Keycloak: {callback}keycloak", f"Google: {callback}google", ": Google takes only addresses that start with https, except localhost."])
        # One that somebody came back from at that address has it registered already: the way back names the other alone.
        con = self.con()
        one = next(p for p in providers.listed(con) if p.name == "Keycloak")
        con.execute("UPDATE IdentityProvider SET settings = ? WHERE id = ?", (json.dumps({**one.settings, "return_url": callback + "keycloak"}), one.id))
        self.assertNotIn(f"Keycloak: {callback}keycloak", moved("game.example.net:9000"))
        # Over HTTPS, as the server says it is reached.
        self.place.fetch = lambda path, token=None: (200, '{"https": true}')
        self.assertIn("Keycloak: https://game.example.net:9000/opendmtq/sso/callback/keycloak", moved("game.example.net:9000"))
        # A database that cannot say it stops no change of the address: nothing is said.
        os.remove(self.place.environ()["OPENDMTQ_DB"])
        self.assertEqual(moved("play.example.net"), [])

    def test_what_is_on_and_signs_nobody_in(self):
        # What status and doctor say of the services, beside what the Status page does.
        attention = lambda: signin.SignIn(self.place, db.InProcess()).attention()
        self.assertEqual(attention(), [])
        self.keycloak()
        self.directory()
        self.assertEqual(attention(), [])
        con = self.con()
        ids = {p.name: p for p in providers.listed(con)}

        def put(name, **columns):
            con.execute(f"UPDATE IdentityProvider SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?", (*columns.values(), ids[name].id))
        # Known there by another address; not reached at its last sign-in.
        put("Keycloak", settings=json.dumps({**ids["Keycloak"].settings, "return_url": "http://192.168.0.9/opendmtq/sso/callback/keycloak"}))
        put("Active Directory", fail_at=200, fail_why="no_answer", fail_values=json.dumps({"host": "dc1.corp.example", "port": 636}))
        self.assertEqual(attention(), [
            ("Keycloak", "nobody can sign in until its redirect address is registered there: "
                         "http://play.example.com:8791/opendmtq/sso/callback/keycloak"),
            ("Active Directory", "nobody can sign in now. Nothing answers at dc1.corp.example. "
                                 'Test it: ./opendmtq signin test "Active Directory"')])
        # Restored without the key its secret was kept with.
        put("Keycloak", settings=json.dumps(ids["Keycloak"].settings))
        put("Active Directory", fail_at=None, fail_why=None)
        con.execute("DELETE FROM ServerKey WHERE name = 'secrets'")
        self.assertEqual(attention(), [
            ("Keycloak", 'nobody can sign in until its client secret is entered again: ./opendmtq signin change "Keycloak" --client-secret-file -'),
            ("Active Directory", 'nobody can sign in until its password is entered again: ./opendmtq signin change "Active Directory" --bind-password-file -')])
        # Off, it is meant to sign nobody in.
        self.run_it("off", "Keycloak")
        self.run_it("off", "Active Directory")
        self.assertEqual(attention(), [])

    def test_a_server_that_is_not_ready(self):
        path = self.place.environ()["OPENDMTQ_DB"]
        con = sqlite3.connect(path)
        con.execute("DELETE FROM OdqSchema")
        con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (1, '0.12.0', 1, 'test')")
        con.commit()
        con.close()
        self.assertEqual(self.run_it("list")[1], "error the server has not started with this release yet: start it")
        os.remove(path)
        self.assertIn("the server has no database yet: start it once first", self.run_it("list")[1])
        self.place.env = {}
        self.assertIn("run ./opendmtq setup first", self.run_it("list")[1])

    def test_every_setting_the_pages_and_the_api_have(self):
        names = {*owner.ANSWERS, *owner.PEOPLE, *owner.SETTINGS["oidc"], *owner.SETTINGS["ldap"], *providers.SECRETS["oidc"], *providers.SECRETS["ldap"], "name", "doors"}
        self.assertEqual(set(signin.OPTIONS) - {"preset", "links"}, names)
        parser = argparse.ArgumentParser()
        signin.add_commands(parser.add_subparsers(), lambda name, args: None)
        for argv in (["signin", "add", "oidc"], ["signin", "change", "x"]):
            self.assertLessEqual(names, set(vars(parser.parse_args(argv))))
        self.assertEqual(tuple(sorted(signin.DOORS)), tuple(sorted(providers.DOORS)))
        self.assertEqual(signin.WHO, owner.WHO)
        self.assertEqual(signin.PRESETS, tuple(p["id"] for p in presets.PRESETS))


if __name__ == "__main__":
    unittest.main()
