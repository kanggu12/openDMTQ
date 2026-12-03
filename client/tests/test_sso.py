"""Signing in with one of a server's providers in the PC's browser: what the server lists, the port the browser comes back to,
the one answer taken, what is kept and what is never written down; against a stand-in site, the browser played by a plain
request."""

import http.client
import io
import logging
import os
import re
import socket
import threading
import time
from unittest import mock

from opendmtq_client import actions, browser_signin, i18n, sso
from opendmtq_client import server as srv
from opendmtq_client import state as st
from tests import stub
from tests.base import Folder


def ask(port, path, host=None, method="GET", headers=None):
    """A request to the launcher's own port: (status, text, headers)."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request(method, path, headers=dict(headers or {}, Host=host or "127.0.0.1:%d" % port))
        answer = connection.getresponse()
        return answer.status, answer.read().decode("utf-8", "replace"), answer.headers
    finally:
        connection.close()


def listening(port):
    """Whether anything answers on a port of this machine's loopback address."""
    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class Protocol(Folder):
    def test_the_providers_are_read_with_care(self):
        good = {"id": "club", "name": "  Club \u202e\n ID ", "kind": "oidc"}
        found = sso.providers({"providers": [
            good, {"id": "office", "name": "Office", "kind": "ldap"},
            # No provider a launcher could use: no name, no ID of one, a kind it does not know, one listed twice, no object.
            {"id": "a", "name": "", "kind": "oidc"}, {"id": "a b", "name": "A", "kind": "oidc"},
            {"id": "../x", "name": "A", "kind": "oidc"}, {"id": "later", "name": "Later", "kind": "saml"},
            # A row as a server lists a service: its mark, and no kind.
            {"id": "4f1c2a9b7d3e5f60", "name": "Keycloak", "preset": "keycloak"},
            {"id": "club", "name": "Again", "kind": "oidc"}, {"id": 7, "name": "A", "kind": "oidc"}, "club", None]})
        self.assertEqual(found, [{"id": "club", "name": "Club ID", "kind": "oidc"},
                                 {"id": "office", "name": "Office", "kind": "ldap"},
                                 {"id": "4f1c2a9b7d3e5f60", "name": "Keycloak", "kind": "oidc", "preset": "keycloak"}])
        # The letters on its button: those of the service it is, or of any other.
        self.assertEqual([sso.mark(p) for p in sso.in_browser(found)], ["ID", "K"])
        self.assertEqual(sso.mark(sso.listed([{"id": "a", "name": "A", "preset": "a newer one"}])[0]), "ID")
        self.assertEqual([p["id"] for p in sso.in_browser(found)], ["club", "4f1c2a9b7d3e5f60"])
        self.assertEqual([p["id"] for p in sso.in_form(found)], ["office"])
        # A server from before them, and answers that are none.
        for nothing in ({}, {"providers": None}, {"providers": "club"}, {"providers": {}}, [], None):
            self.assertEqual(sso.providers(nothing), [], nothing)
        # A name of any length, a list of any length.
        many = sso.listed([{"id": "p%d" % i, "name": "N" * 500, "kind": "oidc"} for i in range(500)])
        self.assertEqual((len(many), len(many[0]["name"])), (sso.MOST, sso.NAME_CHARS))

    def test_the_challenge_is_the_verifiers_s256(self):
        # RFC 7636's own example (appendix B).
        self.assertEqual(sso.challenge_of("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
                         "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
        made = {sso.secret() for _ in range(20)}
        self.assertEqual(len(made), 20)
        for one in made:
            self.assertRegex(one, r"\A[A-Za-z0-9_-]{43}\Z")

    def test_what_the_browser_brings_is_read_with_care(self):
        code, mark = "a" * 43, "m" * 43
        self.assertEqual(sso.returned("code=%s&state=%s" % (code, mark), mark), (code, None, ""))
        self.assertEqual(sso.returned("error=not_allowed&provider=4f1c2a9b7d3e5f60&state=" + mark, mark), (None, "not_allowed", ""))
        # Whose account an error is about: one line of a name's length, with an error alone and said once.
        for who, shown in (("yuna.s", "yuna.s"), ("a%0Ab%00c", "a b c"), ("N" * 500, "N" * sso.NAME_CHARS), ("a&who=b", ""), ("", "")):
            self.assertEqual(sso.returned("error=off&who=%s&state=%s" % (who, mark), mark), (None, "off", shown), who)
        self.assertEqual(sso.returned("code=%s&who=yuna.s&state=%s" % (code, mark), mark), (code, None, ""))
        # Without the mark of this sign-in, with another, with it twice.
        for state in ("", "&state=", "&state=" + "n" * 43, "&state=%s&state=%s" % (mark, mark), "&state=%E3%85%8B"):
            self.assertEqual(sso.returned("code=" + code + state, mark), (None, None, ""), state)
            self.assertEqual(sso.returned("error=cancelled&who=a" + state, mark), (None, None, ""), state)
        # Twice the same, both at once, none, a code that is none, an error's name that is none.
        for query in ("code=%s&code=%s" % (code, code), "code=%s&error=off" % code, "", "provider=club", "code=short",
                      "code=" + "%3Cb%3E" * 20, "error=%3Cscript%3E", "error=off&error=down",
                      "&".join("a%d=1" % i for i in range(100))):
            self.assertEqual(sso.returned(query + "&state=" + mark, mark), (None, None, ""), query)

    def test_every_end_has_its_words(self):
        for name, (key, sentence) in sso.REFUSALS.items():
            self.assertIn(key, i18n.TEXT, name)
            for language in ("en", "ko"):
                # Without the account's name there, and with it where its words have a place for it.
                for who in ("", "yuna.s"):
                    error = srv.refusal(name, "Club ID", who)
                    said = i18n.Words(language).error(error)
                    self.assertNotIn("{", said, (name, language))
                    self.assertNotIn("_", said, "the error's raw name")
                    self.assertEqual("yuna.s" in said, error.key.endswith(".who"), (name, language))
                    self.assertNotIn("yuna.s", str(error), "the log's sentence")
            # The log's sentence names nobody.
            self.assertNotIn("Club ID", sentence)
        self.assertEqual(srv.refusal("a_newer_servers_word", "Club ID").key, "error.sso.refused")
        # Another account of the service may do where this one is what was refused, and only there.
        for name, another in (("not_allowed", True), ("no_account", True), ("account_off", True), ("off", True), ("person_off", False), ("down", False),
                              ("cancelled", False), ("ran_out", False)):
            self.assertIs(srv.refusal(name, "Club ID").another, another, name)
        self.assertLessEqual(set(sso.ANOTHER), set(sso.REFUSALS))

    def test_the_address_asks_for_another_account_where_it_is_wanted(self):
        self.assertNotIn("other", sso.start_address("http://127.0.0.1", "club", 5, "c"))
        self.assertTrue(sso.start_address("http://127.0.0.1", "club", 5, "c", True).endswith("&other=1"))


class Flows(Folder):
    def setUp(self):
        super().setUp()
        self.site = stub.Site()
        self.site.providers = [stub.CLUB, stub.DIRECTORY]
        self.site.start()
        self.state = st.LauncherState()
        actions.connect(self.state, self.site.url)
        # All the log of a test, to look for what must never be in it.
        self.log = io.StringIO()
        self.handler = logging.StreamHandler(self.log)
        self.level = browser_signin.log.level
        browser_signin.log.addHandler(self.handler)
        browser_signin.log.setLevel(logging.DEBUG)
        self.flows = []

    def tearDown(self):
        browser_signin.log.removeHandler(self.handler)
        browser_signin.log.setLevel(self.level)
        for flow in self.flows:
            flow.cancel()
            flow.close()
        self.site.stop()
        super().tearDown()

    def flow(self, provider=stub.CLUB):
        flow = actions.browser_sign_in(self.state, provider)
        self.flows.append(flow)
        return flow

    def browser(self, flow, address=None):
        """The browser at work on a thread of its own: {"page": (status, text, headers)} once it has its last page."""
        got = {}

        def work():
            got["page"] = stub.browse(address or flow.address)

        got["thread"] = threading.Thread(target=work, daemon=True)
        got["thread"].start()
        return got

    def page(self, browser):
        browser["thread"].join(20)
        return browser["page"]

    def assertNothingLeft(self, flow):
        self.assertFalse(flow.listening)
        self.assertFalse(listening(flow.port))

    def test_from_the_button_to_the_sign_in(self):
        self.assertEqual(self.state.server()["providers"], [stub.CLUB, stub.DIRECTORY])
        flow = self.flow()
        self.assertTrue(listening(flow.port))
        browser, said = self.browser(flow), []
        answer = actions.end_browser_sign_in(self.state, flow, coming=lambda on: said.append("coming"))
        self.assertEqual(answer["account"], stub.LINKED_ACCOUNT)
        self.assertEqual(said, ["coming"])
        server = self.state.server()
        # Kept as a sign-in with a password is, and how it was made.
        self.assertTrue(self.state.signed_in(server))
        self.assertEqual((server["account"], server["cookie"], server["provider"]),
                         (stub.LINKED_ACCOUNT, self.site.cookie, "club"))
        # The start had everything the server needs, and the verifier nowhere.
        start, = self.site.starts
        self.assertEqual(sorted(start), ["challenge", "door", "port", "provider"])
        self.assertEqual((start["door"], start["provider"], start["port"]), ("launcher", "club", str(flow.port)))
        # The browser ends on the launcher's own page, after the server signed in.
        status, text, _headers = self.page(browser)
        self.assertEqual(status, 200)
        self.assertIn("<h1><img", text)
        self.assertIn("Signed in", text)
        self.assertIn("Server: Stand-in, account: sena", text)
        self.assertNothingLeft(flow)
        # The sign-in is asked of the server with it from here on.
        self.assertEqual(srv.app_info(server["url"], server["cookie"])["package"], "app.example.stand.in")
        # And ended as any other.
        actions.sign_out(self.state)
        self.assertFalse(self.state.signed_in(server))
        self.assertEqual((server["provider"], server["account"], server["fill"]), ("club", None, None))

    def test_a_password_after_it_is_the_way_in_again(self):
        server = self.state.server()
        server.update(provider="club")
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        self.assertIsNone(server["provider"])

    def test_every_refusal_is_said_in_the_launcher_and_in_the_browser(self):
        for language, words in (("en", i18n.Words("en")), ("ko", i18n.Words("ko"))):
            self.state.language = language
            for name, (key, _sentence) in sso.REFUSALS.items():
                self.site.provider_answer = name
                flow = self.flow()
                browser = self.browser(flow)
                with self.assertRaises(srv.ServerError) as caught:
                    actions.end_browser_sign_in(self.state, flow)
                self.assertEqual(caught.exception.key, key, name)
                status, text, _headers = self.page(browser)
                self.assertEqual(status, 200)
                # The page's words are the launcher's own, in its language.
                import html
                self.assertIn(html.escape(words.error(caught.exception)), text, (language, name))
                self.assertIn('<html lang="%s">' % language, text)
                self.assertIn(words("signin.page.title.no"), text)
                self.assertNothingLeft(flow)
        self.assertFalse(self.state.signed_in(self.state.server()))

    def test_what_the_exchange_refuses_is_said_as_the_form_says_it(self):
        for answer, key in (((403, {"error": "banned", "reason": "Made-up scores", "until": 1999999999}),
                             "error.signin.banned_until"),
                            ((403, {"error": "banned", "reason": "Made-up scores", "until": None}), "error.signin.banned"),
                            ((403, {"error": "off"}), "error.signin.off"),
                            ((429, {"error": "throttled"}), "error.signin.throttled"),
                            ((429, {"error": "throttled", "minutes": 17}), "error.signin.throttled_for"),
                            ((503, {"error": "down"}), "error.signin.down"),
                            ((500, {}), "error.server.answered")):
            self.site.exchange = answer
            flow = self.flow()
            browser = self.browser(flow)
            with self.assertRaises(srv.ServerError) as caught:
                actions.end_browser_sign_in(self.state, flow)
            self.assertEqual(caught.exception.key, key, answer)
            self.assertIn("Not signed in", self.page(browser)[1])
            self.assertNothingLeft(flow)
        self.assertIsNone(self.state.server()["cookie"])

    def test_a_directorys_account_in_the_form(self):
        # What the server says of it, in the words a service's button has, with the directory's name: the answer's, else the
        # one that is listed. A wrong password, a ban and an account switched off here are said as ever.
        for answer, key, name in (((403, {"error": "off", "why": "person_locked", "name": "Harbour Office"}),
                                   "error.sso.person_locked.who", "Harbour Office"),
                                  ((401, {"error": "wrong", "why": "person_stopped", "name": "Harbour Office"}),
                                   "error.sso.person_stopped.who", "Harbour Office"),
                                  ((403, {"error": "off", "why": "person_expired", "name": "Harbour Office"}),
                                   "error.sso.person_expired.who", "Harbour Office"),
                                  ((403, {"error": "off", "why": "password_expired"}), "error.sso.person_password", "Office"),
                                  ((403, {"error": "off", "why": "account_off", "name": "Office"}), "error.signin.off", None),
                                  ((403, {"error": "not_allowed", "why": "no_account"}), "error.sso.no_account.who", "Office"),
                                  ((403, {"error": "not_allowed", "why": "rules_refuse"}), "error.sso.not_allowed.who", "Office"),
                                  # A reason a newer server has: its one word.
                                  ((403, {"error": "not_allowed", "why": "a_newer_one"}), "error.sso.not_allowed.who", "Office"),
                                  ((503, {"error": "provider_down", "name": "Harbour Office"}), "error.sso.down",
                                   "Harbour Office"),
                                  ((503, {"error": "down"}), "error.signin.down", None),
                                  ((403, {"error": "off"}), "error.signin.off", None),
                                  ((429, {"error": "throttled", "minutes": 17}), "error.signin.throttled_for", None),
                                  ((401, {"error": "wrong"}), "error.signin.wrong", None)):
            self.site.signin = answer
            with self.assertRaises(srv.ServerError) as caught:
                actions.sign_in(self.state, "someone", "a password")
            self.assertEqual(caught.exception.key, key, answer)
            for language in ("en", "ko"):
                said = i18n.Words(language).error(caught.exception)
                (self.assertIn if name else self.assertNotIn)(name or "Office", said, (language, answer))
                # Whose account, as it was typed.
                self.assertEqual("someone" in said, caught.exception.key.endswith(".who"), (language, answer))
        self.assertIsNone(self.state.server()["cookie"])

    def test_the_server_away_at_the_exchange(self):
        # The server goes while the player is on the provider's page: the code is there, nobody takes it.
        self.site.provider_answer = "wait"
        flow = self.flow()
        self.site.stop()
        try:
            browser = self.browser(flow, "http://127.0.0.1:%d/done?code=%s&state=%s" % (flow.port, "a" * 43, flow.mark))
            with self.assertRaises(srv.ServerError) as caught:
                actions.end_browser_sign_in(self.state, flow)
            self.assertEqual(caught.exception.key, "error.server.refused")
            self.assertIn("Not signed in", self.page(browser)[1])
            self.assertNothingLeft(flow)
        finally:
            # tearDown stops the one that is there.
            self.site = stub.Site().start()

    def test_only_the_one_answer_is_taken(self):
        self.site.exchange_takes = 0.5
        flow = self.flow()
        came = {}

        def wait():
            came["answer"] = flow.wait()

        waiting = threading.Thread(target=wait, daemon=True)
        waiting.start()
        done = "/done?code=%s&state=%s" % ("a" * 43, flow.mark)
        # Another page, another name for this address (a web page's own, pointed here), what a web page asks for in the
        # background, no answer in it, two at once, a method that is none: each refused, and the wait goes on.
        self.assertEqual(ask(flow.port, "/favicon.ico")[0], 404)
        self.assertEqual(ask(flow.port, "/")[0], 404)
        self.assertEqual(ask(flow.port, done, host="evil.example:%d" % flow.port)[0], 404)
        self.assertEqual(ask(flow.port, done, host="localhost:%d" % flow.port)[0], 404)
        for what in ("image", "script", "empty", "iframe"):
            self.assertEqual(ask(flow.port, done, headers={"Sec-Fetch-Dest": what})[0], 404)
            self.assertEqual(ask(flow.port, "/done?error=cancelled&state=" + flow.mark, headers={"Sec-Fetch-Dest": what})[0], 404)
        for query in ("", "?state=" + flow.mark, "?code=%s&error=cancelled&state=%s" % ("a" * 43, flow.mark), "?code=%E3%85%8B&state=" + flow.mark,
                      # And what any program on this PC can send: no mark of this sign-in.
                      "?error=cancelled&provider=club", "?code=" + "a" * 43, "?error=cancelled&state=" + "a" * 43):
            status, text, _headers = ask(flow.port, "/done" + query)
            self.assertEqual(status, 400, query)
            self.assertIn("The PC client is not waiting for this sign-in.", text)
        self.assertEqual(ask(flow.port, done, method="POST")[0], 501)
        self.assertTrue(waiting.is_alive())
        self.assertTrue(flow.listening)
        # The real one, and a second while the server is asked about the first.
        first = self.browser(flow)
        while not self.site.codes and first["thread"].is_alive():
            time.sleep(0.01)
        time.sleep(0.2)
        status, text, _headers = ask(flow.port, done)
        self.assertEqual(status, 400)
        self.assertIn("The PC client is not waiting for this sign-in.", text)
        self.assertEqual(self.page(first)[0], 200)
        waiting.join(20)
        self.assertEqual(came["answer"]["account"], stub.LINKED_ACCOUNT)
        self.assertEqual(len([r for r in self.site.requests if r[1] == sso.EXCHANGE]), 1)

    def test_a_code_of_another_sign_in_signs_in_to_nothing(self):
        # A page that sends this PC's browser to the port with a code of its own: the code was given for another verifier's
        # challenge, so the server gives no sign-in for it, and the launcher is signed in to nobody's account.
        other = self.flow()
        self.site.codes["b" * 43] = {"challenge": other.mark}
        flow, told, came = self.flow(), [], {}
        waiting = threading.Thread(target=lambda: came.update(answer=actions.end_browser_sign_in(self.state, flow, told.append)), daemon=True)
        waiting.start()
        # Even with this sign-in's own mark: its page says that it is none, and the wait goes on.
        status, text, _headers = ask(flow.port, "/done?code=%s&state=%s" % ("b" * 43, flow.mark))
        self.assertEqual(status, 200)
        self.assertIn("This sign-in ran out or was used already.", text)
        self.assertTrue(waiting.is_alive())
        self.assertEqual((told, self.state.server()["cookie"]), ([True, False], None))
        # The browser of this one is still let in.
        self.assertEqual(self.page(self.browser(flow))[0], 200)
        waiting.join(20)
        self.assertEqual((came["answer"]["account"], told), (stub.LINKED_ACCOUNT, [True, False, True]))

    def test_a_program_on_this_pc_cannot_end_the_wait(self):
        # One that finds the port and does all it can without the sign-in's mark: errors, codes, and connections that say
        # nothing or never finish what they say, more of them than the listener answers at one time, all the while.
        flow, came, over = self.flow(), {}, threading.Event()
        held, refused = [], []

        def connections():
            """Connections kept open that say nothing, or a little of a request."""
            while not over.is_set():
                try:
                    one = socket.create_connection(("127.0.0.1", flow.port), timeout=2)
                    if len(held) % 2:
                        one.sendall(b"GET /done?error=cancelled HTTP/1.1\r\nHost: ")
                    held.append(one)
                except OSError:
                    return
                time.sleep(0.002)

        def answers():
            """Answers that are none."""
            while not over.is_set():
                for query in ("error=cancelled&provider=club", "code=" + "x" * 43):
                    try:
                        refused.append(ask(flow.port, "/done?" + query)[0])
                    except (OSError, http.client.HTTPException):
                        pass

        programs = [threading.Thread(target=work, daemon=True) for work in (connections, answers)]
        waiting = threading.Thread(target=lambda: came.update(answer=flow.wait()), daemon=True)
        waiting.start()
        for program in programs:
            program.start()
        try:
            while len(held) < 3 * browser_signin.MOST_AT_ONCE and not over.wait(0.05):
                self.assertTrue(programs[0].is_alive())
            self.assertTrue(waiting.is_alive())
            started = time.monotonic()
            self.assertEqual(self.page(self.browser(flow))[0], 200)
            waiting.join(10)
            self.assertEqual(came["answer"]["account"], stub.LINKED_ACCOUNT)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            over.set()
            for program in programs:
                program.join(10)
            for one in held:
                one.close()
        self.assertEqual(set(refused), {400})
        self.assertEqual(len([r for r in self.site.requests if r[1] == sso.EXCHANGE]), 1)

    def test_connections_that_say_nothing_keep_nobody_waiting(self):
        # A browser opens connections ahead of need and sends nothing on them.
        flow = self.flow()
        silent = [socket.create_connection(("127.0.0.1", flow.port)) for _ in range(3)]
        try:
            browser = self.browser(flow)
            started = time.monotonic()
            self.assertEqual(flow.wait()["account"], stub.LINKED_ACCOUNT)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(self.page(browser)[0], 200)
        finally:
            for one in silent:
                one.close()

    def test_cancel_closes_the_port(self):
        self.site.provider_answer = "wait"
        flow = self.flow()
        threading.Timer(0.2, flow.cancel).start()
        with self.assertRaises(browser_signin.Cancelled):
            actions.end_browser_sign_in(self.state, flow)
        self.assertNothingLeft(flow)
        self.assertIsNone(self.state.server()["cookie"])

    def test_cancelled_while_the_server_is_asked_keeps_nothing(self):
        self.site.exchange_takes = 0.5
        flow = self.flow()
        browser = self.browser(flow)
        with self.assertRaises(browser_signin.Cancelled):
            actions.end_browser_sign_in(self.state, flow, coming=lambda on: flow.cancel())
        self.assertIsNone(self.state.server()["cookie"])
        self.assertIn("The sign-in was cancelled in the PC client.", self.page(browser)[1])
        self.assertNothingLeft(flow)

    def test_the_wait_has_an_end(self):
        self.site.provider_answer = "wait"
        flow = self.flow()
        started = time.monotonic()
        with self.assertRaises(browser_signin.OutOfTime) as caught:
            flow.wait(seconds=0.4)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(caught.exception.key, "error.sso.timeout")
        self.assertNothingLeft(flow)
        # What the launcher waits is what a server keeps a sign-in begun.
        self.assertEqual(sso.WAIT, 600)

    def test_the_port_is_this_pcs_alone(self):
        flow = self.flow()
        self.assertEqual(flow._listener.socket.getsockname(), ("127.0.0.1", flow.port))
        self.assertFalse(flow._listener.allow_reuse_address)
        # Nothing else may take it while it is held, and it is another one each time.
        with socket.socket() as other, self.assertRaises(OSError):
            other.bind(("127.0.0.1", flow.port))
        self.assertNotEqual(self.flow().port, flow.port)

    def test_no_port_for_the_browser_is_an_error_to_say(self):
        with mock.patch.object(browser_signin._Listener, "server_bind", side_effect=OSError(98, "in use")):
            with self.assertRaises(OSError):
                actions.browser_sign_in(self.state, stub.CLUB)

    def test_the_page_it_ends_on_asks_nothing_and_runs_nothing(self):
        flow = self.flow()
        browser = self.browser(flow)
        flow.wait()
        _status, text, headers = self.page(browser)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("script", text.lower())
        # Nothing of it comes from anywhere else: its pictures are in it, no link, no address.
        self.assertEqual(re.findall(r'(?:src|href)="(?!data:image/png;base64,)', text), [])
        self.assertNotIn("http", text)
        # Its style is the one the policy allows, and none is written into an element.
        self.assertNotIn(" style=", text)

    def test_a_name_with_marks_is_text_on_the_page(self):
        self.state.server()["name"] = "<b>Club</b> & co"
        flow = self.flow()
        browser = self.browser(flow)
        flow.wait()
        text = self.page(browser)[1]
        self.assertIn("&lt;b&gt;Club&lt;/b&gt; &amp; co", text)
        self.assertNotIn("<b>", text)

    def test_nothing_of_it_is_written_down(self):
        secrets_of = []
        for answer in ("ok", "not_allowed"):
            self.site.provider_answer = answer
            flow = self.flow()
            secrets_of += [flow._verifier, sso.challenge_of(flow._verifier)]
            browser = self.browser(flow)
            # What anyone may send to the port is not written down either.
            ask(flow.port, "/somewhere?code=" + "typed-by-hand-123456")
            try:
                actions.end_browser_sign_in(self.state, flow)
            except srv.ServerError as e:
                logging.getLogger("opendmtq_client").info("no sign-in came of it: %s", e)
            self.page(browser)
        self.state.save()
        secrets_of += list(self.site.codes) + ["typed-by-hand-123456", "/done", "code=", "challenge=", "Club ID"]
        log = self.log.getvalue()
        self.assertIn("in the browser", log)
        for one in secrets_of:
            self.assertNotIn(one, log)
        # The settings keep the sign-in and its provider, nothing of how it was made.
        with open(st.LauncherState.path(), encoding="utf-8") as f:
            kept = f.read()
        for one in secrets_of[:4]:
            self.assertNotIn(one, kept)

    def test_the_settings_keep_the_providers_and_the_way_in(self):
        self.state.server().update(provider="club")
        self.state.save()
        again = st.LauncherState.load()
        self.assertEqual(again.server()["providers"], [stub.CLUB, stub.DIRECTORY])
        self.assertEqual(again.server()["provider"], "club")
        # A settings file of a launcher from before them, or with something else in their place.
        for entry in ({"url": "http://a.test"}, {"url": "http://a.test", "providers": "club", "provider": 7},
                      {"url": "http://a.test", "providers": [None, {"id": 1}], "provider": None}):
            read = st._server(entry)
            self.assertEqual((read["providers"], read["provider"]), ([], None), entry)

    def test_the_list_follows_the_server(self):
        server = self.state.server()
        self.site.providers = [stub.CLUB]
        self.assertIs(actions.reach(self.state), True)
        self.assertEqual(server["providers"], [stub.CLUB])
        self.assertEqual(actions.providers(self.state), [stub.CLUB])
        # The server put back to a version from before them.
        self.site.providers = None
        self.assertEqual(actions.providers(self.state), [])
        self.assertEqual(server["providers"], [])
        # Away for a moment: what it listed stays.
        self.site.providers = [stub.CLUB]
        actions.reach(self.state)
        with mock.patch.object(srv, "about", side_effect=srv.ServerError("gone", "error.server.unreachable", base="x")):
            self.assertIsInstance(actions.reach(self.state), srv.ServerError)
        self.assertEqual(server["providers"], [stub.CLUB])

    def test_no_browser_is_an_error_to_say(self):
        with mock.patch.object(actions.safety, "refuse_windows_in_tests"), \
                mock.patch.object(actions.sys, "platform", "linux"), \
                mock.patch("webbrowser.open", return_value=False) as opened:
            with self.assertRaises(OSError):
                actions.open_url("http://127.0.0.1:9/")
        opened.assert_called_once()


class Page(Folder):
    def test_both_ends_in_both_languages(self):
        from opendmtq_client import done_page
        for language in ("en", "ko"):
            words = i18n.Words(language)
            for tone in ("ok", "warn", "bad"):
                text = done_page.page(words, tone, "A line")
                self.assertIn("A line", text)
                self.assertIn(words("signin.page.then"), text)
                self.assertIn('alt="%s"' % words("signin.page.title.ok" if tone == "ok" else
                                                         "signin.page.title.no"), text)
                # The lamp of the PC client's tones: a dot, a yellow ring, a red dot.
                self.assertIn('<i class="%s"></i>' % tone, text)
                # Small enough to come at once from this PC.
                self.assertLess(len(text), 200000)
        self.assertTrue(os.path.isabs(st.LauncherState.path()))
