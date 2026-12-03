"""The addresses a browser goes through on its way to a sign-in service and back (admin/sso.py), for the admin pages, the
players' site and the PC client, with a service made here (test_signin_providers.Lying): what each answers, what it keeps in a
cookie, and what it never tells. Flask and the sign-ins' libraries are in the tools image; without them this is skipped."""

import hashlib
import hmac
import html
import importlib.util
import json
import logging
import re
import threading
import time
import unittest
import urllib.parse
from unittest import mock

from tests import test_signin_providers as made

HAVE = made.HAVE and importlib.util.find_spec("flask") is not None
if HAVE:
    from opendmtq_tools import admin, metrics
    from opendmtq_tools.signin import events, flows, handoff, ldap, links, oidc, providers, reach
    from opendmtq_tools.signin.errors import SignInError
    from opendmtq_tools.signin.mapping import Person
    from tests.test_admin import Install

# The server's own address, and the server PC's localhost.
HOST = "dmtq.example.test:8791"
HOME, LOCAL = "http://" + HOST, "http://localhost:8791"


def setUpModule():
    """The keys the made service signs with."""
    made.setUpModule()


def query(url):
    """An address's query as a dict."""
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def hidden(page):
    """A page's hidden fields."""
    return dict(re.findall(r'<input type="hidden" name="([^"]*)" value="([^"]*)">', page.get_data(as_text=True)))


@unittest.skipUnless(HAVE, "needs Flask, PyJWT and cryptography (the tools image has them)")
class Doors(unittest.TestCase):
    """Every address, in a server of its own with one service."""

    def setUp(self):
        for kept in (oidc._kept, reach._gates, ldap._slow, ldap._took):
            kept.clear()
        metrics.reset()
        self.install = Install()
        self.install.__enter__()
        self.addCleanup(self.install.__exit__)
        host = mock.patch.object(admin.core, "PUBLIC_HOST", HOST)
        host.start()
        self.addCleanup(host.stop)
        self.there = made.Lying()
        threading.Thread(target=self.there.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.there.server_close)
        self.addCleanup(self.there.shutdown)
        with admin.core.db() as con:
            self.p = providers.add(con, {"kind": "oidc", "name": "Office", "on": True, "settings": {
                "preset": "keycloak", "issuer": self.there.issuer, "client_id": "opendmtq"}, "secrets": {"client_secret": "s3cret"},
                "rules": {"rules": [{"group": "boss", "role": "admin"}], "default": "player"}})
        self.browser = admin.app.test_client()

    def get(self, url, browser=None, **kw):
        """A browser at an address of this server: HOME's unless it names another."""
        at = urllib.parse.urlsplit(url)
        return (browser or self.browser).get(at.path + ("?" + at.query if at.query else ""),
                                             base_url=f"{at.scheme}://{at.netloc}" if at.netloc else HOME, **kw)

    def post(self, url, data, browser=None, home=HOME):
        """The same, sending a form."""
        return (browser or self.browser).post(url, data=data, base_url=home)

    def start(self, door="site", browser=None, at=HOME, **more):
        """The button of the service pressed at a door."""
        return self.get(f"{at}/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": door, **more}), browser)

    def there_and_back(self, left, browser=None, **answer):
        """The service's answer to a browser that left for it, brought back by it."""
        self.assertEqual(left.status_code, 302, left.get_data(as_text=True)[:500])
        sent = query(left.location)
        self.assertTrue(left.location.startswith(self.there.issuer + "/auth?"), left.location)
        self.there.nonce = sent["nonce"]
        self.back = sent["redirect_uri"] + "?" + urllib.parse.urlencode(
            answer or {"state": sent["state"], "code": "the-one-time-code", "iss": self.there.issuer})
        if answer:
            self.back += "&" + urllib.parse.urlencode({"state": sent["state"]})
        return self.get(self.back, browser)

    def told(self, answer, browser=None):
        """What a person reads of a sign-in that did not go through: above the form of the admin pages' sign-in page the
        browser was sent to, or on the page it stands on."""
        if answer.status_code == 302:
            answer = self.get(answer.location, browser)
        said = re.search(r'<p class="(?:error|land-why)" role="alert">(.*?)</p>', answer.get_data(as_text=True), re.S)
        return html.unescape(re.sub("<[^>]+>", "", said.group(1))) if said else None

    def one(self, sql, *params):
        """A value of the server's database."""
        with admin.core.db() as con:
            return con.value(sql, params)

    def count(self, door, outcome):
        """How many sign-ins the server's figures count."""
        return metrics._counters.get(("opendmtq_signins_total", (door, outcome)), 0)

    def test_the_players_site(self):
        # SSO-008: the cookie a browser leaves with, the page that brings it to the site, and the account it is signed in to.
        left = self.start(next="/opendmtq/ranking.php?song=1&page=2")
        cookie = left.headers["Set-Cookie"]
        for part in ("opendmtq_sso=", "HttpOnly", "SameSite=Lax", "Path=/opendmtq/sso", "Max-Age=600"):
            self.assertIn(part, cookie)
        self.assertNotIn("Secure", cookie)
        page = self.there_and_back(left)
        self.assertEqual(page.status_code, 200)
        self.assertIn('method="post" action="/opendmtq/login.php"', page.get_data(as_text=True))
        sent = hidden(page)
        self.assertEqual(sent["next"].replace("&amp;", "&"), "/opendmtq/ranking.php?song=1&page=2")
        with admin.core.db() as con:
            row = con.row("SELECT account, next, expires FROM OneTimeLink WHERE hash = ?", (hashlib.sha256(sent["once"].encode()).hexdigest(),))
        self.assertEqual((row[0], row[1]), ("sena", "/opendmtq/ranking.php?song=1&page=2"))
        self.assertTrue(0 < row[2] - time.time() <= 60)
        # No session of the admin pages, and no address that another site is told.
        self.assertNotIn("session=", page.headers.get("Set-Cookie", ""))
        self.assertEqual((page.headers["Cache-Control"], page.headers["Referrer-Policy"]), ("no-store", "no-referrer"))
        # Two tabs of one browser, each ends.
        first, second = self.start(), self.start()
        self.assertEqual(query(first.location)["state"] == query(second.location)["state"], False)
        self.assertEqual(self.there_and_back(second).status_code, 200)
        self.assertEqual(self.there_and_back(first).status_code, 200)
        # A page that is none of this server's.
        for page in ("https://elsewhere.example.com/", "//elsewhere.example.com", "/\\elsewhere", "javascript:alert(1)", "/a b", "/" + "x" * 2000):
            self.assertEqual(hidden(self.there_and_back(self.start(next=page)))["next"], "/opendmtq/", page)

    def test_the_admin_pages(self):
        # SSO-009: a session as after a password, for an account with admin rights alone; the record and the figures say it.
        self.there.claims = {"groups": ["/boss"]}
        came = self.there_and_back(self.start("admin", next="/opendmtq/admin/songs?q=1"))
        self.assertEqual((came.status_code, came.location), (302, "/opendmtq/admin/songs?q=1"))
        page = self.get("/opendmtq/admin/accounts")
        self.assertEqual(page.status_code, 200)
        self.assertIn("sena", page.get_data(as_text=True))
        self.assertIn(("login:ok", "sena, 127.0.0.1, Office", "sena"), [tuple(r) for r in self.rows("SELECT what, target, who FROM AuditLog")])
        self.assertEqual(self.count("admin", "ok"), 1)
        self.assertEqual(self.one("SELECT signed_in_at IS NOT NULL FROM SiteUser WHERE name = 'sena'"), 1)
        # A page outside these, and a person without the rights: the sign-in page, which says so once.
        for page in ("/opendmtq/", "https://elsewhere.example.com/opendmtq/admin/", "//x"):
            self.assertEqual(self.there_and_back(self.start("admin", next=page)).location, "/opendmtq/admin/")
        self.there.claims = {}
        other = admin.app.test_client()
        no = self.there_and_back(self.start("admin", other, next="/opendmtq/admin/songs"), other)
        self.assertEqual(urllib.parse.urlsplit(no.location).path, "/opendmtq/admin/login")
        self.assertEqual((sorted(query(no.location)), query(no.location)["next"]), (["next", "sso"], "/opendmtq/admin/songs"))
        self.assertNotRegex(no.location, "sena|Office|not_admin")
        self.assertEqual(self.told(no, other), "sena of Office has no admin rights on this server.")
        self.assertEqual(self.told(no, other), None, "said a second time")
        self.assertEqual(self.get("/opendmtq/admin/", other).status_code, 302)
        self.assertEqual(self.count("admin", "not_allowed"), 1)
        self.assertIn(("login:failed", "sena, 127.0.0.1, Office"), [tuple(r) for r in self.rows("SELECT what, target FROM AuditLog")])
        # And whoever came in with the rights they no longer have is out at their next page.
        self.assertEqual(self.get("/opendmtq/admin/accounts").status_code, 302)
        # The admin pages are off without the owner's password, whoever asks.
        with mock.patch.object(admin.core, "PASSWORD", ""):
            self.assertEqual(self.start("admin").location, "/opendmtq/admin/login")

    def rows(self, sql, *params):
        """Rows of the server's database."""
        with admin.core.db() as con:
            return con.rows(sql, params)

    def test_the_pc_client(self):
        # SSO-034: back to the listener on the visitor's own computer, with a code that only its verifier can use.
        challenge = flows.challenge_of("v" * 43)
        came = self.there_and_back(self.start("launcher", port=49152, challenge=challenge))
        self.assertTrue(came.location.startswith("http://127.0.0.1:49152/done?code="), came.location)
        code = query(came.location)["code"]
        with admin.core.db() as con:
            row = con.row("SELECT kind, value, expires FROM ShownOnce WHERE token_hash = ?", (hashlib.sha256(code.encode()).hexdigest(),))
        self.assertEqual((row[0], json.loads(row[1])), ("sso_launcher", {"account": "sena", "provider": self.p.id, "challenge": challenge}))
        self.assertTrue(0 < row[2] - time.time() <= 60)
        # Someone who says no there.
        no = self.there_and_back(self.start("launcher", port=49152, challenge=challenge), error="access_denied", iss=self.there.issuer)
        self.assertEqual(no.location, f"http://127.0.0.1:49152/done?error=cancelled&provider={self.p.id}")
        # A port or a challenge that is none goes nowhere.
        for more in ({"port": 80}, {"port": "49152@elsewhere.example.com"}, {"port": 70000}, {"port": ""}, {"challenge": "short"}, {"challenge": ""}):
            answer = self.start("launcher", **{"port": 49152, "challenge": challenge, **more})
            self.assertEqual((answer.status_code, answer.location), (400, None), more)

    def test_begun_at_another_address(self):
        # SSO-035: to the server's own address once, where the service comes back to; a sign-in to the admin pages begun on the
        # server PC's localhost goes back there, for that browser alone.
        moved = self.start(at="http://192.168.0.10:8791", next="/opendmtq/songs.php")
        self.assertEqual(urllib.parse.urlsplit(moved.location).netloc, HOST)
        self.assertEqual(query(moved.location), {"provider": self.p.id, "door": "site", "next": "/opendmtq/songs.php", "moved": "1"})
        self.assertNotIn("Set-Cookie", moved.headers)
        self.there_and_back(self.get(moved.location))
        # Behind a proxy that hides the address: not sent round and round.
        self.assertTrue(self.get(moved.location.replace(HOST, "proxy.internal")).location.startswith(self.there.issuer))

        self.there.claims = {"groups": ["/boss"]}
        moved = self.start("admin", at=LOCAL, next="/opendmtq/admin/songs")
        self.assertEqual(query(moved.location)["from"], LOCAL)
        self.assertIn("opendmtq_sso=", moved.headers["Set-Cookie"])
        back = self.there_and_back(self.get(moved.location))
        self.assertTrue(back.location.startswith(LOCAL + "/opendmtq/sso/open#"), back.location)
        self.assertNotIn("session=", back.headers.get("Set-Cookie", ""))
        key = back.location.split("#")[1]
        # Not for a browser that was sent the address: the admin account would be someone else's choice.
        stranger = admin.app.test_client()
        self.assertEqual(self.post("/opendmtq/sso/open", {"key": key}, stranger, LOCAL).status_code, 400)
        self.assertEqual(self.post("/opendmtq/sso/open", {"key": key}, home=LOCAL).status_code, 400, "used")
        key = self.there_and_back(self.get(self.start("admin", at=LOCAL, next="/opendmtq/admin/songs").location)).location.split("#")[1]
        inside = self.post("/opendmtq/sso/open", {"key": key}, home=LOCAL)
        self.assertEqual((inside.status_code, inside.location), (302, "/opendmtq/admin/songs"))
        self.assertEqual(self.get(LOCAL + "/opendmtq/admin/accounts").status_code, 200)
        self.assertEqual(self.get("/opendmtq/admin/accounts").status_code, 302, "signed in at the server's own address too")
        # One that does not go through is told there too.
        self.there.claims = {}
        no = self.there_and_back(self.get(self.start("admin", at=LOCAL).location))
        self.assertTrue(no.location.startswith(LOCAL + "/opendmtq/admin/login?"), no.location)
        self.assertEqual(self.told(no, admin.app.test_client()), "sena of Office has no admin rights on this server.")
        # No other address is gone back to.
        for other in ("https://elsewhere.example.com", "http://localhost.elsewhere.example.com", "http://localhost@elsewhere.example.com",
                      "http://127.0.0.1:8791/x", "http://192.168.0.10:8791"):
            left = self.get("/opendmtq/sso/start?" + urllib.parse.urlencode({
                "provider": self.p.id, "door": "admin", "from": other, "fit": flows.challenge_of("x" * 43)}))
            self.assertTrue(self.there_and_back(left).location.startswith("/opendmtq/admin/login?"), other)

    def test_over_https(self):
        # SSO-036: the cookies of a server over HTTPS stay there, also behind the server's own doors, which say how the visit came.
        through = {"X-Forwarded-Host": "dmtq.example.test", "X-Forwarded-Proto": "https"}
        with mock.patch.multiple(admin.core, PUBLIC_HOST="dmtq.example.test:443", server_health=lambda fresh=False: {"ok": True, "https": True}):
            left = self.get("http://admin:8000/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "site"}), headers=through)
            self.assertEqual(query(left.location)["redirect_uri"], "https://dmtq.example.test:443/opendmtq/sso/callback")
            self.assertIn("Secure", left.headers["Set-Cookie"])
            plain = self.get("http://dmtq.example.test/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "site"}),
                             headers={**through, "X-Forwarded-Proto": "http"})
            self.assertNotIn("Set-Cookie", plain.headers)

    def test_one_that_does_not_go_through(self):
        # SSO-037: the words are this server's own, never a text of the service's or of whoever made the address.
        free = {"error": "server_error", "error_description": "<script>alert(1)</script>", "iss": self.there.issuer}
        over = "This sign-in took too long, or was begun in another browser."
        for door, back in (("site", 'href="/opendmtq/login.php?next=%2Fopendmtq%2Fsongs.php"'), ("admin", None)):
            no = self.there_and_back(self.start(door, next="/opendmtq/songs.php"), **free)
            # The site's is a page of its own with the way back; the admin pages' is their sign-in page.
            self.assertEqual(no.status_code, 400 if back else 302)
            self.assertNotIn("script>alert", no.get_data(as_text=True) + str(no.location))
            if back:
                self.assertIn(back, no.get_data(as_text=True))
            self.assertEqual(self.told(no), "The sign-in at Office could not be finished. The server's owner sees why on the Sign-in page.")
            self.assertEqual(self.count(door, "refused"), 1)
            # Back again with the same address: the sign-in was taken.
            self.assertEqual(self.told(self.get(self.back)), over)
        # Another browser, no state, one that is none: no door to go back to.
        for url in ("/opendmtq/sso/callback", "/opendmtq/sso/callback?code=x", "/opendmtq/sso/callback?state=x&code=x",
                    "/opendmtq/sso/callback?state=" + "x" * 43 + ".elsewhere"):
            self.assertEqual((self.get(url).status_code, self.get(url).location, self.told(self.get(url))), (400, None, over), url)
        # A door that is none, a service that is none (removed while its button stood on a page) or is off.
        self.assertEqual(self.start("test").status_code, 400)
        self.assertEqual(self.start("").status_code, 400)
        gone = "This server no longer uses that sign-in service."
        self.assertEqual(self.told(self.get("/opendmtq/sso/start?door=site&provider=none")), gone)
        with admin.core.db() as con:
            providers.turn(con, self.p.id, False)
        self.assertEqual(self.told(self.start()), gone)
        # A person whom the rules let in nowhere: by their own name there, which is in no address.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"on": True, "rules": {"default": "refuse"}})
        no = self.there_and_back(self.start())
        self.assertEqual((no.status_code, self.told(no)), (403, "sena of Office may not sign in to this server."))
        # One that does not answer: told, kept in its record once with what its words take, and the figures count every one.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"settings": {"issuer": "http://127.0.0.1:9/x"}})
        for _ in range(2):
            no = self.start()
            self.assertEqual((no.status_code, self.told(no)),
                             (503, "Office is not answering. Sign in with this server's ID and password, or try again in a moment."))
        with admin.core.db() as con:
            line, p = events.listed(con, self.p.id, 1)[0], providers.one(con, self.p.id)
        self.assertEqual((line["why"], line["values"]), ("no_answer", {"address": "127.0.0.1:9"}))
        self.assertEqual((p.fail_why, p.fail_values), ("no_answer", {"address": "127.0.0.1:9"}))

    def test_one_time_addresses(self):
        # SSO-038: a trial sign-in shows what came of it and nothing is made; an account's link says first what it links, and is
        # used up by the person alone.
        with admin.core.db() as con:
            providers.turn(con, self.p.id, False)
            made_for = handoff.open_once(con, HOME, "trial", self.p.id)
        opened = self.get("/opendmtq/sso/open")
        self.assertEqual((opened.status_code, hidden(opened)), (200, {"key": ""}))
        self.assertIn("location.hash", opened.get_data(as_text=True))
        key = made_for["url"].split("#")[1]
        tried = self.there_and_back(self.post("/opendmtq/sso/open", {"key": key}))
        self.assertEqual(tried.status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(handoff.trial_result(con, made_for["result"])["who"], "sena")
        self.assertEqual(self.one("SELECT COUNT(*) FROM SiteUser"), 0)
        self.assertEqual(self.post("/opendmtq/sso/open", {"key": key}).status_code, 400)
        # A trial that cannot even begin: the sheet that waits for it is told too.
        with admin.core.db() as con:
            made_for = handoff.open_once(con, HOME, "trial", self.p.id)
        with mock.patch.object(oidc, "discover_for_sign_in", side_effect=SignInError("timeout", address="x", seconds=10)):
            self.assertEqual(self.post("/opendmtq/sso/open", {"key": made_for["url"].split("#")[1]}).status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(handoff.trial_result(con, made_for["result"])["why"], "timeout")
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('mina', 'pbkdf2_sha256$x', '', 1)")
            link = handoff.open_once(con, HOME, "link", self.p.id, "mina")["url"].split("#")[1]
        for _ in range(2):
            # Whatever reads a message's links opens it, and posts the key as the page does: it is still there.
            asks = self.post("/opendmtq/sso/open", {"key": link})
            self.assertEqual((asks.status_code, asks.location), (200, None))
        self.assertIn("mina", asks.get_data(as_text=True))
        linked = self.there_and_back(self.post("/opendmtq/sso/open", hidden(asks)))
        self.assertEqual(linked.status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(links.account_of(con, self.p.id, "person-1"), "mina")
        self.assertEqual(self.post("/opendmtq/sso/open", {"key": link, "go": "1"}).status_code, 400)
        for key in ("", "x", "x" * 5000):
            self.assertEqual(self.post("/opendmtq/sso/open", {"key": key}).status_code, 400)

    def test_signing_out_there(self):
        # SSO-039: only where it is set, to the service this browser came in with, and back to the page it left.
        self.assertEqual(self.get("/opendmtq/sso/out?door=site").location, "/opendmtq/login.php")
        self.there_and_back(self.start())
        self.assertEqual(self.get("/opendmtq/sso/out?door=site").location, "/opendmtq/login.php", "not set")
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"settings": {"sign_out_there": True}})
        self.there.claims = {"groups": ["/boss"]}
        for door, at, page in (("site", HOME, "/opendmtq/login.php"), ("admin", HOME, "/opendmtq/admin/login"),
                               ("admin", LOCAL, LOCAL + "/opendmtq/admin/login")):
            with self.subTest(door=door, at=at):
                if at == HOME:
                    self.there_and_back(self.start(door))
                else:
                    key = self.there_and_back(self.get(self.start(door, at=at).location)).location.split("#")[1]
                    self.post("/opendmtq/sso/open", {"key": key}, home=at)
                out = self.get(f"{at}/opendmtq/sso/out?door={door}")
                self.assertTrue(out.location.startswith(self.there.issuer + "/logout?"), out.location)
                sent = query(out.location)
                self.assertEqual((sent["client_id"], sent["post_logout_redirect_uri"]), ("opendmtq", HOME + "/opendmtq/sso/callback"))
                self.assertEqual(self.get(HOME + "/opendmtq/sso/callback?state=" + sent["state"]).location, page)
                # Once: signed out there.
                self.assertFalse(self.get(f"{at}/opendmtq/sso/out?door={door}").location.startswith("http"))
        # An address in the state that is not the server PC's own.
        import base64
        for other in ("https://elsewhere.example.com", "x"):
            state = "signed-out.site." + base64.urlsafe_b64encode(other.encode()).decode().rstrip("=")
            self.assertEqual(self.get("/opendmtq/sso/callback?state=" + state).location, "/opendmtq/login.php")
        # A service that does not answer keeps nobody signed in here.
        self.there_and_back(self.start())
        with mock.patch.object(oidc, "sign_out_url", side_effect=SignInError("timeout", address="x", seconds=10)):
            self.assertEqual(self.get("/opendmtq/sso/out?door=site").location, "/opendmtq/login.php")

    def test_the_sites_own_question(self):
        # SSO-043: an ID and a password asked of the directories, only with the server's signature for that very body.
        with admin.core.db() as con:
            key = metrics.internal_key(lambda: con)
            providers.add(con, {"kind": "ldap", "name": "School", "on": True, "settings": {"urls": ["ldaps://dc.example.com"]}})
        asked = {"login": "juno", "password": "a made-up password", "door": "site", "address": "192.168.1.20"}

        def ask(body=None, when=None, key=key, sign=None, **change):
            """The question as the site sends it: (status, the answer)."""
            raw = json.dumps({**asked, **change}, separators=(",", ":")).encode() if body is None else body
            when = int(time.time()) if when is None else when
            signed = hashlib.sha256(raw if sign is None else sign).hexdigest()
            header = f"{when}:" + hmac.new(key.encode(), f"sso-check:{when}:{signed}".encode(), hashlib.sha256).hexdigest()
            r = self.browser.post("/opendmtq/sso/check", data=raw, headers={"X-OpenDMTQ-Internal": header, "Content-Type": "application/json"})
            return r.status_code, r.get_json()

        def check(_db, provider, login, password, until=None):
            """A directory with one person."""
            if (login, password) != ("juno", "a made-up password"):
                raise SignInError("password_wrong" if login == "juno" else "nobody", login=login)
            return Person("s1", "juno")

        with mock.patch.object(ldap, "check", check):
            with admin.core.db() as con:
                school = providers.listed(con)[1].id
            self.assertEqual(ask(), (200, {"outcome": "ok", "why": "", "account": "juno", "provider": school, "name": "School",
                                           "counts": False}))
            self.assertEqual([ask(password="x")[1][k] for k in ("why", "counts")], ["password_wrong", True])
            self.assertEqual(ask(login="admin")[1]["why"], "nobody", "the owner's ID is asked for nowhere")
            self.assertEqual(ask(address="unknown")[1]["outcome"], "ok")
            self.assertEqual(ask(door="admin")[1]["why"], "not_admin")
        for what, answer in (("another key", ask(key="00" * 32)), ("too old", ask(when=int(time.time()) - 61)),
                             ("from the future", ask(when=int(time.time()) + 61)), ("another body", ask(sign=b"{}")), ("empty", ask(body=b"")),
                             ("too long", ask(body=b"x" * 9000))):
            self.assertEqual(answer, (403, {"error": "signature"}), what)
        self.assertEqual(self.browser.post("/opendmtq/sso/check", json=asked).status_code, 403)
        for body in (b"{", b"[]", b"{}", b'"x"', json.dumps({**asked, "door": "test"}).encode(), json.dumps({**asked, "login": 1}).encode()):
            self.assertEqual(ask(body=body), (400, {"error": "bad_request"}), body)
        # The same signature as the site's PHP makes for the same question.
        body = b'{"login":"sena","password":"a made-up password","door":"site","address":"192.168.1.20"}'
        header = "1764745200:a4aaae81e6be7923df059c48b04ab6ec2bab6ebcfab80745ca2a8e81cfc0283e"
        self.assertTrue(admin.sso.signed(header, "00112233445566778899aabbccddeeff" * 2, body, 1764745200))

    def test_what_the_logs_have(self):
        # SSO-044: the request log has the path of a callback, not the service's one-time code.
        record = logging.LogRecord("gunicorn.access", logging.INFO, "", 0, '"%(r)s" %(s)s', None, None)
        record.args = {"r": "GET /opendmtq/sso/callback?state=s&code=c HTTP/1.1", "U": "/opendmtq/sso/callback", "q": "state=s&code=c", "s": 302}
        self.assertTrue(all(f.filter(record) for f in logging.getLogger("gunicorn.access").filters))
        self.assertEqual(record.getMessage(), '"GET /opendmtq/sso/callback HTTP/1.1" 302')
        record.args = {"r": "GET /opendmtq/admin/songs?q=1 HTTP/1.1", "U": "/opendmtq/admin/songs", "q": "q=1", "s": 200}
        self.assertTrue(all(f.filter(record) for f in logging.getLogger("gunicorn.access").filters))
        self.assertEqual(record.getMessage(), '"GET /opendmtq/admin/songs?q=1 HTTP/1.1" 200')
        # What this service itself logs of a sign-in that fails there: nothing of the code, the token or the secret.
        with self.assertLogs(level=logging.DEBUG) as logged:
            logging.getLogger("a test").info("something")
            self.there.token = lambda: self.there.signed(aud="x", azp="x")
            self.there_and_back(self.start())
            self.there.answers["/token"] = (400, {"error": "invalid_client"})
            self.there_and_back(self.start())
        self.assertFalse([line for line in logged.output if re.search("the-one-time-code|s3cret|eyJ", line)])

    def test_with_no_database(self):
        # SSO-045: a database that is away: the owner signs in as always, and these addresses say that the sign-in did not go
        # through, without an error of the server's own.
        left = self.start()
        with mock.patch.object(admin.core, "DB", self.install.path("state/none.db3")):
            owner = admin.app.test_client()
            self.assertEqual(self.post("/opendmtq/admin/login", {"name": "admin", "password": "pw"}, owner).location, "/opendmtq/admin/")
            for url in ("/opendmtq/sso/start?door=site&provider=" + self.p.id, "/opendmtq/sso/out?door=site",
                        "/opendmtq/sso/callback?state=" + query(left.location)["state"] + "&code=c"):
                answer = self.get(url)
                self.assertIn(answer.status_code, (302, 503), url)
            self.assertEqual(self.post("/opendmtq/sso/open", {"key": "x"}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
