"""The sign-in services' commands at a terminal (opendmtq_cli/signin.py), and how both programs end a command that is stopped or
whose reader has gone, without a server."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from opendmtq_cli import db, signin

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

KEYCLOAK = {"preset": "keycloak", "name": "Keycloak", "kind": "oidc", "return_url": "http://192.168.0.10:8791/opendmtq/sso/callback/keycloak",
            "register": "Valid redirect URIs", "fit_says": "",
            "asks": [{"name": "address", "label": "Address", "example": "https://sso.example.com"}, {"name": "realm", "label": "Realm", "example": "home"}]}
ADDED = {"ok": True, "says": "Keycloak is added.", "service": {"kind": "oidc", "name": "Keycloak"}}


class Place(db.Place):
    """An install of which the test answers the steps: what was asked, and what was said."""

    def __init__(self, tries=()):
        self.tries, self.asked, self.said, self.health = list(tries), [], [], ""

    def values(self):
        return {"PUBLIC_HOST": "192.168.0.10:8791"}

    def environ(self):
        return {}

    def fetch(self, path, token=None):
        return 200, self.health

    def run(self, step, environ, what, at, args):
        self.asked.append((what, at, args))
        return {"presets": {"ok": True, "items": [KEYCLOAK]}, "add": ADDED}.get(what) or self.tries.pop(0)

    def say(self, msg=""):
        self.said.append(msg)

    ok = warn = say

    def rows(self, pairs):
        self.said += [f"{label} {value}" for label, value in pairs]

    def die(self, msg):
        self.said.append(msg)
        raise SystemExit(1)


def stopped(note):
    return {"ok": True, "passed": False, "person": None, "steps": [{"state": "bad", "label": "Client ID and secret", "note": note, "fix": ""}]}


PASSED = {"ok": True, "passed": True, "person": None, "steps": []}


def options(*words):
    """The command's own options, as a command line gives them."""
    ap = argparse.ArgumentParser()
    signin.add_commands(ap.add_subparsers(), lambda name, args: None)
    return ap.parse_args(["signin", "add", "keycloak", *words])


class TerminalTest(unittest.TestCase):
    def add(self, place, typed, secrets=(), words=()):
        """`signin add keycloak` with these answers typed: (exit status, the questions)."""
        questions, typed, secrets = [], iter(typed), iter(secrets)

        def answer(answers):
            def one(prompt):
                questions.append(prompt)
                got = next(answers)
                if isinstance(got, type):
                    raise got
                return got
            return one
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", answer(typed)), mock.patch.object(db, "ask_password", answer(secrets)):
            try:
                return signin.SignIn(place, place).add(options(*words)), questions
            except SystemExit as e:
                return e.code, questions

    def test_after_a_test_that_stops_each_answer_is_kept_by_enter(self):
        # A wrong secret after three right answers: the same questions with what was typed, the secret never shown (before, the
        # command ended, and everything was typed again).
        place = Place([stopped("Keycloak refused them"), PASSED])
        code, questions = self.add(place, ["https://sso.example.com", "home", "opendmtq", "", "", ""], ["wrong-secret", "right-secret"])
        self.assertEqual(code, 0, place.said)
        self.assertEqual(questions, ["Address (such as https://sso.example.com): ", "Realm (such as home): ", "Client ID: ", "Client secret: ",
                                     "Address [https://sso.example.com]: ", "Realm [home]: ", "Client ID [opendmtq]: ", "Client secret (Enter: as before): "])
        kept = {"preset": "keycloak", "address": "https://sso.example.com", "realm": "home", "client_id": "opendmtq", "client_secret": "right-secret", "on": True}
        self.assertEqual([(what, args["given"]) for what, _, args in place.asked if what == "add"], [("add", kept)])
        self.assertNotIn("wrong-secret", "\n".join(place.said + questions))

    def test_an_answer_that_cannot_be_kept_is_asked_again(self):
        place = Place([{"ok": False, "why": "bad_fields", "fields": [["address", "An address on the internet starts with https://."]]}, PASSED])
        code, questions = self.add(place, ["http://sso.example.com", "home", "opendmtq", "https://sso.example.com", "", ""], ["s", ""])
        self.assertEqual(code, 0, place.said)
        self.assertIn("--address: An address on the internet starts with https://.", place.said)
        self.assertEqual(place.asked[-1][2]["given"]["client_secret"], "s")

    def test_what_the_options_say_is_not_asked_again(self):
        place = Place([stopped("Keycloak refused them")])
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "secret"), "w", encoding="utf-8") as f:
                f.write("s\n")
            code, questions = self.add(place, [], words=["--address", "https://sso.example.com", "--realm", "home", "--client-id", "opendmtq",
                                                         "--client-secret-file", os.path.join(d, "secret")])
        self.assertEqual((code, questions, place.said[-1]), (1, [], "Nothing was added."))

    def test_the_answers_end_ends_the_command(self):
        # Ctrl+D at a question, and at one asked again.
        for typed, tries in (([EOFError], []), (["https://sso.example.com", "home", "opendmtq", EOFError], [stopped("no")])):
            place = Place(tries)
            code, _ = self.add(place, typed, ["s"])
            self.assertEqual((code, place.said[-1]), (1, "Nothing was changed."))

    def test_a_secrets_file_as_an_editor_or_powershell_writes_it(self):
        # With a mark at its start, in UTF-16, with blanks around a client's secret: the secret (before, the service refused it, or
        # it "held characters that cannot be used"). A password may end in a blank.
        with tempfile.TemporaryDirectory() as d:
            for what, data in (("plain", b"Xk3vQ9 pLm2\r\nmore\n"), ("a mark", b"\xef\xbb\xbfXk3vQ9 pLm2\r\n"), ("blanks", b"  Xk3vQ9 pLm2 \n"),
                               ("UTF-16", "﻿Xk3vQ9 pLm2\r\n".encode("utf-16-le")), ("UTF-16, the other way round", "﻿Xk3vQ9 pLm2\r\n".encode("utf-16-be"))):
                path = os.path.join(d, "file")
                with open(path, "wb") as f:
                    f.write(data)
                one = signin.SignIn(Place(), None)
                self.assertEqual(one.secret(path, "Client secret"), "Xk3vQ9 pLm2", what)
                self.assertEqual(one.secret(path, "Service account's password"), "  Xk3vQ9 pLm2 " if what == "blanks" else "Xk3vQ9 pLm2", what)
                self.assertEqual(db.read_secret(path), "  Xk3vQ9 pLm2 " if what == "blanks" else "Xk3vQ9 pLm2", what)
        self.assertIsNone(db.read_secret(os.path.join(d, "none")))

    def test_the_doors_with_blanks_or_commas(self):
        one = signin.SignIn(Place(), None)
        for words in (["site", "admin"], ["site,admin"], ["site,", "admin"]):
            self.assertEqual(one.given(options("--doors", *words))["doors"], ["site", "admin"], words)
        with self.assertRaises(SystemExit):
            one.given(options("--doors", "site,phone"))
        # One line, without the command's whole usage before it.
        self.assertEqual(one.place.said, ["--doors: phone is none of site, launcher, admin"])

    def test_a_server_not_started_with_this_release_yet(self):
        # What the owner does is start it (before: "db migrate does it").
        for words in ("./opendmtq up does that", "close its window and start OpenDMTQ.exe again"):
            place = Place([{"ok": False, "why": "old_schema"}])
            place.start_words = words
            with self.assertRaises(SystemExit):
                signin.SignIn(place, place).ask("list")
            self.assertEqual(place.said, [f"the server has not started with this release yet: {words}"])

    def test_the_address_it_runs_at_until_its_next_start(self):
        # A port changed and the server not started again: its services still know the one it runs at.
        place = Place()
        place.health = '{"ok": true, "host": "192.168.0.10:8793", "https": false}'
        self.assertEqual(signin.SignIn(place, place).where(), {"host": "192.168.0.10:8793", "https": False})
        self.assertEqual(signin.SignIn(place, place).reached("192.168.0.10:8791"), {"host": "192.168.0.10:8791", "https": False})


@unittest.skipIf(os.name == "nt", "the programs' ends on Linux and macOS")
class EndTest(unittest.TestCase):
    """A command stopped with Ctrl+C, or whose output nobody reads any more, ends quietly (before: a Python traceback)."""

    MAIN = "import sys, time\ndef main():\n    {}\n"

    def program(self, kind, body):
        """One of the two programs' own start files around a command that does body."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        if kind == "compose":
            start, main = os.path.join(d.name, "opendmtq"), os.path.join(d.name, "cli", "opendmtq_cli", "app.py")
            shutil.copy(os.path.join(ROOT, "opendmtq"), start)
        else:
            start, main = os.path.join(d.name, "host", "opendmtq_host", "__main__.py"), os.path.join(d.name, "host", "opendmtq_host", "cli.py")
            os.makedirs(os.path.dirname(start))
            shutil.copy(os.path.join(ROOT, "host", "opendmtq_host", "__main__.py"), start)
        os.makedirs(os.path.dirname(main), exist_ok=True)
        for path, text in ((main, self.MAIN.format(body)), (os.path.join(os.path.dirname(main), "__init__.py"), "")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        return [sys.executable, start]

    def test_ctrl_c_at_a_question(self):
        for kind in ("compose", "host"):
            p = subprocess.Popen([*self.program(kind, "print('asked', flush=True); time.sleep(30)"), "uninstall"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 # As from a terminal, also where these tests run behind a shell's &, which has Ctrl+C ignored.
                                 preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
            self.assertEqual(p.stdout.readline(), "asked\n", kind)
            p.send_signal(signal.SIGINT)
            out, err = p.communicate(timeout=20)
            self.assertEqual((p.returncode, out, err), (130, "", "\n"), kind)

    def test_piped_into_head(self):
        for kind in ("compose", "host"):
            p = subprocess.Popen([*self.program(kind, "[print('line', n) for n in range(200000)]"), "signin"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.stdout.readline(), b"line 0\n", kind)
            p.stdout.close()
            self.assertEqual(p.stderr.read(), b"", kind)
            p.stderr.close()
            self.assertEqual(p.wait(timeout=20), -signal.SIGPIPE, kind)

    def test_the_running_server_outlives_a_connection_its_other_end_closed(self):
        p = subprocess.run([*self.program("host", "import signal; print(signal.getsignal(signal.SIGPIPE) == signal.SIG_IGN)"), "run"], capture_output=True, text=True, timeout=20)
        self.assertEqual((p.stdout, p.stderr), ("True\n", ""))


if __name__ == "__main__":
    unittest.main()
