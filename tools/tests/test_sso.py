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
    from opendmtq_tools.data.db import DbError
    from opendmtq_tools.admin import sso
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


def buttons(page):
    """The forms of a page, in their order: each the fields it sends and its button's words, in the page's own language."""
    text = page.get_data(as_text=True)
    text = re.sub(r'<main [^>]*data-title="[^"]*" hidden>.*?</main>', "", text, flags=re.S)
    return [(dict(re.findall(r'<input type="hidden" name="([^"]*)" value="([^"]*)">', form)), re.sub("<[^>]+>", "", form.partition("<button")[2]).partition(">")[2])
            for form in re.findall(r"<form .*?</form>", text, re.S)]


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

    def opens(self, key, browser=None, home=HOME, **more):
        """A one-time address opened: its page posts the key behind the #, with what the page has for this browser."""
        sent = hidden(self.get(home + "/opendmtq/sso/open", browser))
        return self.post("/opendmtq/sso/open", {**sent, "key": key, **more}, browser, home)

    def link_for(self, account, home=HOME):
        """The key of a one-time address that links account."""
        with admin.core.db() as con:
            return handoff.open_once(con, home, "link", self.p.id, account)["url"].split("#")[1]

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

    def links_them(self, key, browser=None):
        """An account's link followed to its end: opened, signed in there, and the person whom the page names linked."""
        asks = self.there_and_back(self.opens(key, browser, go="1"), browser)
        return self.post("/opendmtq/sso/open", buttons(asks)[0][0], browser)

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
        self.assertEqual((page.headers["Cache-Control"], page.headers["Referrer-Policy"]), ("no-store", "strict-origin"))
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
        # With the challenge, by which the listener knows its own.
        self.assertEqual(query(came.location)["state"], challenge)
        with admin.core.db() as con:
            row = con.row("SELECT kind, value, expires FROM ShownOnce WHERE token_hash = ?", (hashlib.sha256(code.encode()).hexdigest(),))
        self.assertEqual((row[0], json.loads(row[1])), ("sso_launcher", {"account": "sena", "provider": self.p.id, "challenge": challenge}))
        self.assertTrue(0 < row[2] - time.time() <= 60)
        # Someone who says no there.
        no = self.there_and_back(self.start("launcher", port=49152, challenge=challenge), error="access_denied", iss=self.there.issuer)
        self.assertEqual(no.location, f"http://127.0.0.1:49152/done?error=cancelled&provider={self.p.id}&state={challenge}")
        # A port or a challenge that is none goes nowhere.
        for more in ({"port": 80}, {"port": "49152@elsewhere.example.com"}, {"port": 70000}, {"port": ""}, {"challenge": "short"}, {"challenge": ""}):
            answer = self.start("launcher", **{"port": 49152, "challenge": challenge, **more})
            self.assertEqual((answer.status_code, answer.location), (400, None), more)

    def test_the_libraries_are_there_before_anybody_signs_in(self):
        # SSO-028: at the start, those of the services that are on alone; a database that is away is asked again later.
        for on, loaded in ((False, []), (True, ["oidc"])):
            with admin.core.db() as con:
                providers.turn(con, self.p.id, on)
            with mock.patch.object(providers, "library") as library:
                self.assertTrue(sso.load_libraries())
                for t in [t for t in threading.enumerate() if t.name == "signin-libraries"]:
                    t.join()
            self.assertEqual([c.args[0] for c in library.call_args_list], loaded)
        with mock.patch.object(sso, "db", side_effect=DbError("away")):
            self.assertFalse(sso.load_libraries())

    def test_begun_at_another_address(self):
        # SSO-035: to the server's own address once, where the service comes back to; a sign-in to the admin pages begun on the
        # server PC's localhost goes back there, for that browser alone.
        moved = self.start(at="http://192.168.0.10:8791", next="/opendmtq/songs.php")
        self.assertEqual(urllib.parse.urlsplit(moved.location).netloc, HOST)
        self.assertEqual(query(moved.location), {"provider": self.p.id, "door": "site", "next": "/opendmtq/songs.php", "moved": "1"})
        self.assertNotIn("Set-Cookie", moved.headers)
        self.there_and_back(self.get(moved.location))
        # Asked for another account than the one the service knows the browser by, here and over there.
        asked = self.get(self.start(at="http://192.168.0.10:8791", other=1).location)
        self.assertEqual((query(asked.location).get("prompt"), "prompt" in query(self.start().location)), ("login", False))
        self.assertEqual(query(self.start("admin", other=1).location)["prompt"], "login")
        self.assertEqual(query(self.start("launcher", port=49152, challenge=flows.challenge_of("v" * 43), other=1).location)["prompt"], "login")
        # Behind a proxy that hides the address: not sent round and round.
        self.assertTrue(self.get(moved.location.replace(HOST, "proxy.internal")).location.startswith(self.there.issuer))

        self.there.claims = {"groups": ["/boss"]}
        moved = self.start("admin", at=LOCAL, next="/opendmtq/admin/songs")
        self.assertNotIn("localhost", urllib.parse.unquote(moved.location))
        self.assertIn("opendmtq_sso=", moved.headers["Set-Cookie"])
        back = self.there_and_back(self.get(moved.location))
        self.assertTrue(back.location.startswith(LOCAL + "/opendmtq/sso/open#"), back.location)
        self.assertNotIn("session=", back.headers.get("Set-Cookie", ""))
        key = back.location.split("#")[1]
        # Not for a browser that was sent the address: the admin account would be someone else's choice.
        stranger = admin.app.test_client()
        self.assertEqual(self.opens(key, stranger, LOCAL).status_code, 400)
        self.assertEqual(self.opens(key, home=LOCAL).status_code, 400, "used")
        key = self.there_and_back(self.get(self.start("admin", at=LOCAL, next="/opendmtq/admin/songs").location)).location.split("#")[1]
        inside = self.opens(key, home=LOCAL)
        self.assertEqual((inside.status_code, inside.location), (302, "/opendmtq/admin/songs"))
        self.assertEqual(self.get(LOCAL + "/opendmtq/admin/accounts").status_code, 200)
        # At localhost alone: the server's own address set no such cookie (above), and this one is for no other.
        kept = [c for c in inside.headers.getlist("Set-Cookie") if c.startswith("session=")]
        self.assertTrue(kept and "domain=" not in kept[0].lower(), kept)
        # One that does not go through is told there too.
        self.there.claims = {}
        no = self.there_and_back(self.get(self.start("admin", at=LOCAL).location))
        self.assertTrue(no.location.startswith(LOCAL + "/opendmtq/admin/login?"), no.location)
        self.assertEqual(self.told(no, admin.app.test_client()), "sena of Office has no admin rights on this server.")

    def test_no_address_names_where_the_key_goes(self):
        # SSO-066: an admin's browser sent to a link that names an address on their own computer, where another program waits:
        # the key to the admin pages goes nowhere but to a page of this server's that was really left from there.
        self.there.claims = {"groups": ["/boss"]}
        mine = flows.challenge_of("x" * 43)
        for other in ("http://localhost:41999", LOCAL, "https://elsewhere.example.com", "http://localhost.elsewhere.example.com",
                      "http://localhost@elsewhere.example.com", "http://127.0.0.1:8791/x", "http://192.168.0.10:8791"):
            left = self.get("/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "admin", "from": other, "fit": mine}))
            self.assertEqual(self.there_and_back(left).location, "/opendmtq/admin/", other)
        # Whoever says localhost from another computer, through a proxy, or with another port than the server's own.
        through = {"X-Forwarded-Host": "localhost:8791", "X-Real-IP": "172.18.0.1"}
        with mock.patch.dict("os.environ", {"LISTEN_PORT": "8791", "ADMIN_PROXY": "1"}):
            for headers, at_home in (({**through, "X-Real-IP": "203.0.113.9"}, True), ({**through, "X-Server-PC": "no"}, True),
                                     ({**through, "X-Forwarded-Host": "localhost:41999"}, True), (through, False)):
                with mock.patch.object(admin.this_pc, "from_the_stack_gateway", lambda ip: ip == "172.18.0.1"), \
                        mock.patch.object(admin.auth, "client_ip", lambda headers=headers: headers["X-Real-IP"]), \
                        mock.patch.object(admin.this_pc, "passed_on_by_a_proxy", lambda headers=headers: "X-Server-PC" in headers):
                    moved = self.browser.get("/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "admin"}),
                                             base_url="http://admin:8792", headers=headers)
                came = self.there_and_back(self.get(moved.location)).location
                self.assertEqual(came.startswith("/opendmtq/admin/") if at_home else came.startswith(LOCAL + "/opendmtq/sso/open#"), True,
                                 (headers, came))
            # This service's own port, asked on the server PC itself: that one and the server's, and no other program's. In Kubernetes
            # it is a port-forward's, at whichever port its maker chose.
            for port, kubernetes, goes_back in ((41999, False, False), (18791, False, True), (8791, False, True), (80, False, False), (41999, True, True)):
                here = f"http://localhost:{port}" if port != 80 else "http://localhost"
                with mock.patch.object(admin.setup, "IN_KUBERNETES", kubernetes):
                    moved = self.browser.get("/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "admin"}),
                                             base_url=here, environ_overrides={"SERVER_PORT": "18791"})
                    came = self.there_and_back(self.get(moved.location)).location
                    self.assertEqual(came.startswith(here + "/opendmtq/sso/open#"), goes_back, (port, kubernetes, came))

    def test_another_sites_page(self):
        # SSO-066: a page of another site that sends an account's link of its own maker, with the button already pressed: the
        # visitor, who is signed in at the service, goes on signing in to their own account, and the other one never is theirs.
        self.there.claims = {"groups": ["/boss"]}
        self.assertEqual(self.there_and_back(self.start()).status_code, 200)
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('mallory', 'pbkdf2_sha256$x', '', 1)")
        key = self.link_for("mallory")
        # Mallory's own page's field is no use in another browser.
        hers = hidden(self.get("/opendmtq/sso/open", admin.app.test_client()))["fit"]
        mine = hidden(self.get("/opendmtq/sso/open"))["fit"]
        for headers, fit in (({"Sec-Fetch-Site": "cross-site", "Origin": "https://elsewhere.example.com"}, mine), ({"Sec-Fetch-Site": "same-site"}, mine),
                             ({"Origin": "https://elsewhere.example.com"}, mine), ({"Origin": "null"}, mine), ({}, hers), ({}, ""), ({}, None)):
            for more in ({}, {"go": "1"}):
                sent = self.browser.post("/opendmtq/sso/open", data={"key": key, **more, **({"fit": fit} if fit is not None else {})},
                                         base_url=HOME, headers=headers)
                self.assertEqual((sent.status_code, sent.location), (400, None), (headers, fit, more))
        # Sent by her as a message instead, and the button pressed: their person is not moved, and they read why.
        said = self.there_and_back(self.opens(key, go="1"))
        self.assertEqual(self.told(said), "sena of Office signs in to the account sena already. The server's owner can take that link away first.")
        with admin.core.db() as con:
            self.assertEqual((links.account_of(con, self.p.id, "person-1"), links.of_account(con, "mallory")), ("sena", []))
        self.assertEqual(self.one("SELECT admin FROM SiteUser WHERE name = 'mallory'"), 0)
        # Another person at an account that has its own there.
        self.there.claims = {"sub": "person-2", "preferred_username": "juno"}
        other = admin.app.test_client()
        said = self.there_and_back(self.opens(self.link_for("sena"), other, go="1"), other)
        self.assertEqual(self.told(said, other), "The account sena is linked to someone else at Office already. The server's owner can take that link "
                                                 "away first.")
        # The same person again is no one else's; a browser that says the form is of this server's own page, in either way.
        self.there.claims = {}
        for headers in ({"Sec-Fetch-Site": "same-origin", "Origin": HOME}, {"Origin": HOME}, {"Origin": "http://dmtq.example.test"}):
            left = self.browser.post("/opendmtq/sso/open", data={"key": self.link_for("sena"), "fit": mine, "go": "1"}, base_url=HOME, headers=headers)
            self.assertEqual(self.there_and_back(left).status_code, 200)

    def test_a_link_names_whom_it_links(self):
        # SSO-130: a link opened in a browser that somebody else is signed in with at the service, the server's owner or a friend: the
        # service is asked who it is, the page names whom it would link, and the link is there until that is said to be right.
        with admin.core.db() as con:
            for name in ("juno", "hara"):
                con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES (?, 'pbkdf2_sha256$x', '', 1000)", (name,))
            links.link(con, self.p.id, "person-9", "hara", "hara")
            providers.change(con, self.p.id, {"rules": {"rules": [{"group": "players", "role": "player"}], "default": "refuse"}})
        key, other = self.link_for("juno"), admin.app.test_client()
        linked = lambda: self.one("SELECT account FROM IdentityLink WHERE subject = 'person-1'")
        left = self.opens(key, go="1")
        self.assertEqual(query(left.location)["prompt"], "login")
        # One who may not sign in here, and one who has an account: why, and the service again for somebody else.
        for claims, why in (({"sub": "person-2", "preferred_username": "mina", "groups": ["/guests"]}, "mina of Office may not sign in to this server."),
                            ({"sub": "person-9", "preferred_username": "hara", "groups": ["/players"]},
                             "hara of Office signs in to the account hara already. The server's owner can take that link away first.")):
            self.there.claims = claims
            refused = self.there_and_back(left)
            self.assertEqual((refused.status_code, self.told(refused)), (403, why))
            self.assertIn("<h1 class=\"page-title\">Not linked</h1>", refused.get_data(as_text=True))
            [(again, words)] = buttons(refused)
            self.assertEqual(words, "Sign in with another account")
            left = self.post("/opendmtq/sso/open", again)
            self.assertEqual(query(left.location)["prompt"], "login")
        # Cancelled there: the same way again.
        [(again, words)] = buttons(self.there_and_back(left, error="access_denied"))
        self.assertEqual(words, "Sign in again")
        # Somebody who could be linked: named, with nothing linked and the link as good as before.
        self.there.claims = {"groups": ["/players"]}
        asks = self.there_and_back(self.post("/opendmtq/sso/open", again))
        self.assertIn("Link these two accounts?", asks.get_data(as_text=True))
        self.assertEqual(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", asks.get_data(as_text=True))[:2], [("Office", "sena"), ("ID on this server", "juno")])
        (yes, yes_words), (no, no_words) = buttons(asks)
        self.assertEqual((yes_words, no_words, linked()), ("Link", "Sign in with another account", None))
        self.assertEqual(self.one("SELECT COUNT(*) FROM SignInEvent WHERE door = 'link' AND outcome = 'ok'"), 0)
        self.assertEqual(self.opens(key, other).status_code, 200)
        # The page's button is this browser's alone, and no other site's page presses it.
        self.assertEqual(self.post("/opendmtq/sso/open", yes, other).status_code, 400)
        hers = hidden(self.get("/opendmtq/sso/open", other))["fit"]
        self.assertEqual(self.told(self.post("/opendmtq/sso/open", {**yes, "fit": hers}, other), other), "This sign-in took too long, or was begun in another browser.")
        sent = self.browser.post("/opendmtq/sso/open", data=yes, base_url=HOME, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((sent.status_code, linked()), (400, None))
        # Somebody else after all, then the same one; pressed twice, it is linked once and said twice.
        asks = self.there_and_back(self.post("/opendmtq/sso/open", no))
        for _ in range(2):
            done = self.post("/opendmtq/sso/open", buttons(asks)[0][0])
            self.assertEqual(done.status_code, 200)
            self.assertIn("sena of Office is linked to the account juno.", done.get_data(as_text=True))
        self.assertEqual((linked(), self.one("SELECT COUNT(*) FROM SignInEvent WHERE door = 'link' AND outcome = 'ok'")), ("juno", 1))
        self.assertEqual((self.opens(key).status_code, self.post("/opendmtq/sso/open", no).status_code), (400, 302))
        # Back from there with the link used by now: it says so.
        self.there.claims = {"sub": "person-3", "preferred_username": "mallory", "groups": ["/players"]}
        self.assertIn("This link no longer works", self.there_and_back(self.post("/opendmtq/sso/open", no)).get_data(as_text=True))

    def test_a_page_that_stood_too_long(self):
        # SSO-130: the page that names the person, an hour later, and a service that held its visitor longer than a sign-in lasts: the link
        # is opened again.
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('juno', 'pbkdf2_sha256$x', '', 1000)")
        asks = self.there_and_back(self.opens(self.link_for("juno"), go="1"))
        with admin.core.db() as con:
            con.execute("UPDATE ShownOnce SET expires = 1 WHERE kind = 'sso_going'")
        late = self.post("/opendmtq/sso/open", buttons(asks)[0][0])
        slow = self.opens(self.link_for("juno"), go="1")
        with admin.core.db() as con:
            con.execute("UPDATE SignInFlow SET expires = 1")
        for page in (late, self.there_and_back(slow)):
            self.assertEqual((page.status_code, self.told(page), buttons(page)), (400, "This sign-in took too long, or was begun in another browser.", []))
            text = page.get_data(as_text=True)
            self.assertIn("Open the link again.", text)
            self.assertIn("Not linked", text)

    def test_a_trial_with_another_account(self):
        # SSO-131: the trial's page offers the service again for somebody else, as it lets in whom it knows that browser by; the one who
        # waits for the trial has the newest result.
        with admin.core.db() as con:
            made_for = handoff.open_once(con, HOME, "trial", self.p.id)
        left = self.opens(made_for["url"].split("#")[1])
        self.assertNotIn("prompt", query(left.location))
        page = self.there_and_back(left)
        [(again, words)] = buttons(page)
        self.assertEqual(words, "Try another account")
        left = self.post("/opendmtq/sso/open", again)
        self.assertEqual(query(left.location)["prompt"], "login")
        self.there.claims = {"sub": "person-2", "preferred_username": "mina"}
        self.assertIn("mina", self.there_and_back(left).get_data(as_text=True))
        with admin.core.db() as con:
            self.assertEqual(handoff.trial_result(con, made_for["result"])["who"], "mina")
        self.assertEqual(self.one("SELECT COUNT(*) FROM SiteUser"), 0)
        # Nobody was signed in there: there is no other account to speak of.
        self.assertEqual(buttons(self.there_and_back(self.post("/opendmtq/sso/open", again), error="access_denied")), [])

    def test_a_service_that_sends_on_to_another(self):
        # SSO-066: a service set up beside an honest one, whose maker begins a sign-in at the honest one and has another person's
        # browser brought there in it: the person's code comes to the honest one's own address, and nobody else learns it.
        self.there.document = {"authorization_response_iss_parameter_supported": False}
        club = made.Lying()
        threading.Thread(target=club.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(club.server_close)
        self.addCleanup(club.shutdown)
        with admin.core.db() as con:
            second = providers.add(con, {"kind": "oidc", "name": "Club", "on": True, "settings": {
                "preset": "keycloak", "issuer": club.issuer, "client_id": "opendmtq"}})
        maker, person = admin.app.test_client(), admin.app.test_client()
        begun = query(self.start(browser=maker).location)
        theirs = query(self.get("/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": second.id, "door": "site"}), person).location)
        self.assertNotEqual(begun["redirect_uri"], theirs["redirect_uri"])
        # What the club answers with: the person to the honest service, in the maker's sign-in but for the state. The service
        # knows the addresses registered there alone.
        self.there.nonce = begun["nonce"]
        back = begun["redirect_uri"] + "?" + urllib.parse.urlencode({"state": theirs["state"], "code": "the-persons-code"})
        answer = self.get(back, person)
        self.assertEqual((answer.status_code, self.told(answer, person)), (400, "The sign-in at Club could not be finished. The "
                                                                                     "server's owner sees why on the Sign-in page."))
        self.assertEqual((club.forms, self.there.forms), ([], []), "somebody was asked what the code is worth")
        self.assertEqual(self.one("SELECT COUNT(*) FROM SiteUser"), 0)
        self.assertEqual(self.one("SELECT why FROM SignInEvent WHERE provider = ?", second.id), "other_return")

    def test_a_links_account(self):
        # SSO-066: a link works for the account it was made for: not for whoever has that ID after it was renamed or deleted,
        # whether the address was opened before that or after.
        for before in (False, True):
            with self.subTest(opened_before=before):
                with admin.core.db() as con:
                    con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('juno', 'pbkdf2_sha256$x', '', 1000)")
                key = self.link_for("juno")
                asked = self.opens(key)
                self.assertIn("juno", asked.get_data(as_text=True))
                left = self.post("/opendmtq/sso/open", hidden(asked)) if before else None
                with admin.core.db() as con:
                    con.execute("UPDATE SiteUser SET name = 'mallory' WHERE name = 'juno'")
                if not before:
                    self.assertEqual(self.opens(key).status_code, 400, "no such ID now")
                with admin.core.db() as con:
                    con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('juno', 'pbkdf2_sha256$y', '', 2000)")
                if before:
                    self.assertEqual(self.told(self.there_and_back(left)), "No account of this server is linked to sena of Office. "
                                                                             "The server's owner can link one.")
                else:
                    self.assertEqual(self.opens(key, go="1").status_code, 400)
                with admin.core.db() as con:
                    self.assertIsNone(links.account_of(con, self.p.id, "person-1"))
                    con.execute("DELETE FROM SiteUser")

    def test_a_link_is_used_up_by_its_person(self):
        # SSO-078: a link whose sign-in did not go through is there for the next try: the service was away, or the person cancelled. Of two
        # people who opened it, the first one is linked; after that it is used.
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('juno', 'pbkdf2_sha256$x', '', 1000)")
        key = self.link_for("juno")
        with mock.patch.object(oidc, "discover_for_sign_in", side_effect=SignInError("no_answer", address="office")):
            self.assertEqual(self.opens(key, go="1").status_code, 503)
        self.assertIn("cancelled", self.told(self.there_and_back(self.opens(key, go="1"), error="access_denied")))
        # (Somebody whose person has an account already does not use it up either.)
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('hara', 'external:x', '', 1000)")
            links.link(con, self.p.id, "person-9", "hara", "hara")
        self.there.claims = {"sub": "person-9", "preferred_username": "hara"}
        self.assertIn("signs in to the account hara already", self.told(self.there_and_back(self.opens(key, go="1"))))
        first, second = admin.app.test_client(), admin.app.test_client()
        left = self.opens(key, first, go="1"), self.opens(key, second, go="1")
        self.there.claims = {"sub": "person-1", "preferred_username": "juno"}
        asks = self.there_and_back(left[0], first)
        self.there.claims = {"sub": "person-2", "preferred_username": "mallory"}
        theirs = self.there_and_back(left[1], second)
        self.assertEqual(self.post("/opendmtq/sso/open", buttons(asks)[0][0], first).status_code, 200)
        said = self.post("/opendmtq/sso/open", buttons(theirs)[0][0], second)
        self.assertEqual(said.status_code, 400)
        self.assertIn("This link no longer works", said.get_data(as_text=True))
        with admin.core.db() as con:
            self.assertEqual((links.account_of(con, self.p.id, "person-1"), links.account_of(con, self.p.id, "person-2")), ("juno", None))
        self.assertEqual((self.opens(key).status_code, self.opens(key, go="1").status_code), (400, 400))
        self.assertEqual(self.one("SELECT COUNT(*) FROM ShownOnce WHERE kind = 'sso_open'"), 0)

    def test_a_page_full_of_pictures(self):
        # SSO-066: another site's page with a few hundred pictures that are this server's way to a service: none begins a sign-in or
        # is counted, and the people of that address sign in as before. A browser that says nothing of itself is a visitor.
        left = f"{HOME}/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "site"})
        ask = lambda dest, **more: self.get(left, admin.app.test_client(), headers={**({"Sec-Fetch-Dest": dest} if dest else {}), **more}).status_code
        with mock.patch.object(handoff, "STARTS", 3):
            for dest in ("image", "script", "iframe", "empty", "style"):
                self.assertEqual([ask(dest, **{"Sec-Fetch-Site": "cross-site"}) for _ in range(4)], [403] * 4, dest)
            self.assertEqual(self.one("SELECT COUNT(*) FROM SignInFlow"), 0)
            self.assertEqual([ask("document"), ask(""), ask("document", **{"Sec-Fetch-Site": "cross-site"})], [302] * 3)

    def test_a_page_to_go_on_to_that_is_none(self):
        # SSO-066: a line end in the page a sign-in goes on to: the door's own first page.
        for door, first in (("admin", "/opendmtq/admin/"), ("site", "/opendmtq/")):
            for page in ("accounts\r\nSet-Cookie: a=b", "accounts\0", "accounts\u2028x"):
                with admin.app.test_request_context():
                    self.assertEqual(sso.page_of(door, ("/opendmtq/admin/" if door == "admin" else "/opendmtq/") + page), first)

    def test_rights_that_are_gone(self):
        # SSO-067: an admin taken out of the group of a server that lets no one else in: at their next sign-in, which is refused,
        # the rights are gone too, with the admin pages they have open, their API tokens and what their own password opens.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"rules": {"default": "refuse"}})
        self.there.claims = {"groups": ["/boss"]}
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('sena', ?, '', 1, 7)",
                        (admin.auth.account_hash("her own one"),))
            links.link(con, self.p.id, "person-1", "sena")
        self.there_and_back(self.start("admin"))
        with admin.core.db() as con:
            since = con.value("SELECT created_at FROM SiteUser WHERE name = 'sena'")
        with admin.app.test_request_context():
            row, token = admin.tokens.make("deploy", "write", ("sena", False, since))
        ask = lambda: self.get("/opendmtq/api/v1/accounts", admin.app.test_client(), headers={"Authorization": "Bearer " + token}).status_code
        self.assertEqual((ask(), self.get("/opendmtq/admin/accounts").status_code), (200, 200))
        self.there.claims = {"groups": ["/others"]}
        other = admin.app.test_client()
        self.assertEqual(self.told(self.there_and_back(self.start("site", other), other)), "sena of Office may not sign in to this server.")
        self.assertEqual(self.one("SELECT admin FROM SiteUser WHERE name = 'sena'"), 0)
        self.assertEqual((ask(), self.get("/opendmtq/admin/accounts").status_code), (401, 302))
        self.post("/opendmtq/admin/login", {"name": "sena", "password": "her own one"}, other)
        self.assertEqual(self.get("/opendmtq/admin/accounts", other).status_code, 302)

    def test_rights_a_group_gave(self):
        # SSO-067: an admin of the service's group who went on with a link for someone else's account. Its admin rights are theirs: they
        # count for a sign-in through that service, not for the account's password, an API token from before, or another service's person.
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('mallory', ?, '', 1, 7)", (admin.auth.account_hash("mallorys own"),))
        login = lambda browser: self.post("/opendmtq/admin/login", {"name": "Mallory", "password": "mallorys own"}, browser)
        pages = lambda browser: self.get("/opendmtq/admin/accounts", browser).status_code
        with admin.app.test_request_context():
            token = admin.tokens.make("old", "write", ("mallory", False, 7))[1]
        ask = lambda: self.get("/opendmtq/api/v1/accounts", admin.app.test_client(), headers={"Authorization": "Bearer " + token}).status_code
        hers, sena = admin.app.test_client(), admin.app.test_client()
        # Rights given on the Accounts page are the account's, however it signs in.
        self.assertEqual((login(hers).status_code, pages(hers), ask()), (302, 200, 200))
        with admin.core.db() as con:
            con.execute("UPDATE SiteUser SET admin = 0 WHERE name = 'mallory'")
        self.assertEqual((pages(hers), ask()), (302, 401))
        self.there.claims = {"groups": ["/boss"]}
        self.assertEqual(self.links_them(self.link_for("mallory"), sena).status_code, 200)
        self.there_and_back(self.start("admin", sena), sena)
        self.assertEqual((self.one("SELECT admin FROM SiteUser WHERE name = 'mallory'"), pages(sena)), (1, 200))
        self.assertEqual((pages(hers), ask()), (302, 401))
        said = login(admin.app.test_client())
        self.assertEqual((said.status_code, self.told(said)), (200, "Mallory has admin rights through Office alone. Sign in with Office."))
        self.assertEqual((pages(hers), self.count("admin", "not_allowed")), (302, 1))
        # Through another service, where the account is linked to somebody else.
        with admin.core.db() as con:
            club = providers.add(con, {"kind": "oidc", "name": "Club", "on": True, "settings": {
                "preset": "keycloak", "issuer": self.there.issuer, "client_id": "opendmtq"}, "secrets": {"client_secret": "s3cret"}})
            links.link(con, club.id, "person-2", "mallory", "mallory")
        self.there.claims = {"sub": "person-2", "preferred_username": "mallory"}
        third, office = admin.app.test_client(), self.p
        self.p = club
        self.assertEqual(self.told(self.there_and_back(self.start("admin", third), third)), "mallory of Club has no admin rights on this server.")
        self.assertEqual((pages(third), pages(sena)), (302, 200))
        # The owner gives the account the rights: its password opens the pages again. With the service gone nobody's rights are by it.
        self.p = office
        with admin.core.db() as con:
            con.execute("UPDATE SiteUser SET admin_by = '', admin_until = NULL WHERE name = 'mallory'")
        self.assertEqual((login(hers).status_code, pages(hers)), (302, 200))
        with admin.core.db() as con:
            con.execute("UPDATE SiteUser SET admin_by = ?, admin_until = ? WHERE name = 'mallory'", (office.id, int(time.time()) + 999))
            providers.remove(con, office.id)
        self.assertEqual((pages(hers), self.told(login(admin.app.test_client()))), (302, "This account is for the players' site. Only accounts with "
                                                                                              "admin rights open these pages."))

    def test_the_tokens_of_one_who_may_not_come_in(self):
        # SSO-067: an account without a password of its own whose admin rights the owner gave on the Accounts page, and whom the service's
        # rules refuse: what they are signed in with ends, and their API tokens with it. One with a password of its own keeps both.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"rules": {"rules": [{"group": "staff", "role": "player"}], "default": "refuse"}})
        self.there.claims = {"groups": ["/staff"]}
        self.there_and_back(self.start())
        for password, after in ((False, 401), (True, 200)):
            with admin.core.db() as con:
                con.execute("UPDATE SiteUser SET admin = 1")
                if password:
                    con.execute("UPDATE SiteUser SET pass = ?", (admin.auth.account_hash("her own one"),))
            self.there.claims = {"groups": ["/staff"]}
            self.there_and_back(self.start("admin"))
            with admin.app.test_request_context():
                token = admin.tokens.make("deploy", "write", ("sena", False, self.one("SELECT created_at FROM SiteUser")))[1]
            ask = lambda: self.get("/opendmtq/api/v1/accounts", admin.app.test_client(), headers={"Authorization": "Bearer " + token}).status_code
            self.assertEqual((ask(), self.get("/opendmtq/admin/accounts").status_code), (200, 200))
            self.there.claims = {"groups": ["/others"]}
            other = admin.app.test_client()
            self.assertEqual(self.told(self.there_and_back(self.start("site", other), other)), "sena of Office may not sign in to this server.")
            self.assertEqual((ask(), self.get("/opendmtq/admin/accounts").status_code), (after, 200 if password else 302))

    def test_rights_that_end(self):
        # SSO-067: an admin by the service's group who is switched off there never signs in again to lose the rights: thirty days
        # after the last time they are over, with the open admin pages and the API tokens.
        accounts = lambda: {a["name"]: (a["admin"], a["admin_until"], a["admin_service"]) for a in self.get(
            "/opendmtq/api/v1/accounts", admin.app.test_client(), headers={"Authorization": "Bearer " + owners}).get_json()["items"]}

        def passes(seconds):
            """That much time, for the account's rights."""
            with admin.core.db() as con:
                con.execute("UPDATE SiteUser SET admin_until = admin_until - ? WHERE name = 'sena'", (seconds,))

        with admin.app.test_request_context():
            owners = admin.tokens.make("owner's", "write", (admin.core.ADMIN_USER, True, None))[1]
        self.there.claims = {"groups": ["/boss"]}
        began = int(time.time())
        self.there_and_back(self.start("admin"))
        rights, until, service = accounts()["sena"]
        self.assertEqual((rights, service, 0 <= until - began - 30 * 86400 <= 60), (True, "Office", True))
        with admin.app.test_request_context():
            token = admin.tokens.make("deploy", "write", ("sena", False, self.one("SELECT created_at FROM SiteUser WHERE name = 'sena'")))[1]
        ask = lambda: self.get("/opendmtq/api/v1/accounts", admin.app.test_client(), headers={"Authorization": "Bearer " + token}).status_code
        works = lambda: (ask(), self.get("/opendmtq/admin/accounts").status_code)
        passes(30 * 86400 - 300)
        self.assertEqual(works(), (200, 200))
        # At the site too the sign-in moves the end on.
        other = admin.app.test_client()
        self.there_and_back(self.start("site", other), other)
        passes(30 * 86400 - 300)
        self.assertEqual(works(), (200, 200))
        passes(300)
        self.assertEqual(works(), (401, 302))
        self.assertEqual(accounts()["sena"], (False, self.one("SELECT admin_until FROM SiteUser WHERE name = 'sena'"), "Office"))
        self.assertEqual(self.get("/opendmtq/admin/accounts", admin.app.test_client()).status_code, 302)
        # They were on leave: the next sign-in gives the rights again, and the token works as before.
        self.there_and_back(self.start("admin"))
        self.assertEqual(works(), (200, 200))
        # Given on the Accounts page, by the API here: no end, and a sign-in that says the same gives them none.
        change = lambda to: admin.app.test_client().post(f"/opendmtq/api/v1/accounts/sena/make-{to}", base_url=HOME,
                                                         headers={"Authorization": "Bearer " + owners}).status_code
        self.assertEqual((change("admin"), accounts()["sena"]), (200, (True, None, None)))
        self.there_and_back(self.start("admin"))
        self.assertEqual(accounts()["sena"], (True, None, None))
        self.assertEqual((change("player"), accounts()["sena"], ask()), (200, (False, None, None), 401))

    def test_the_owners_id(self):
        # SSO-067: an account of someone else that the owner's new ID is the same as: its person is told so at every door, and
        # nobody is signed in as the owner; nor can a link make one such.
        self.assertEqual(self.there_and_back(self.start()).status_code, 200)
        owner = self.one("SELECT COUNT(*) FROM OneTimeLink")
        with mock.patch.object(admin.core, "ADMIN_USER", "Sena"):
            for door, more in (("site", {}), ("admin", {}), ("launcher", {"port": 49152, "challenge": flows.challenge_of("v" * 43)})):
                said = self.there_and_back(self.start(door, **more))
                if door == "launcher":
                    self.assertEqual(said.location, f"http://127.0.0.1:49152/done?error=owners_id&provider={self.p.id}&who=sena&state={more['challenge']}")
                else:
                    self.assertEqual(self.told(said), "sena of Office is linked to an account with the same ID as the server's owner, and cannot "
                                                      "sign in to it.", door)
            self.there.claims = {"sub": "person-2", "preferred_username": "juno"}
            self.assertIn("same ID as the server's owner", self.told(self.there_and_back(self.opens(self.link_for("sena"), go="1"))))
        self.assertEqual(self.one("SELECT COUNT(*) FROM OneTimeLink"), owner)

    def test_over_https(self):
        # SSO-036: the cookies of a server over HTTPS stay there, also behind the server's own doors, which say how the visit came.
        through = {"X-Forwarded-Host": "dmtq.example.test", "X-Forwarded-Proto": "https"}
        with mock.patch.multiple(admin.core, PUBLIC_HOST="dmtq.example.test:443", server_health=lambda fresh=False: {"ok": True, "https": True}):
            left = self.get("http://admin:8000/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": self.p.id, "door": "site"}), headers=through)
            self.assertEqual(query(left.location)["redirect_uri"], "https://dmtq.example.test:443/opendmtq/sso/callback/keycloak")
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
        for url in ("/opendmtq/sso/callback/keycloak", "/opendmtq/sso/callback/keycloak?code=x", "/opendmtq/sso/callback/keycloak?state=x&code=x",
                    "/opendmtq/sso/callback/keycloak?state=" + "x" * 43 + ".elsewhere"):
            self.assertEqual((self.get(url).status_code, self.get(url).location, self.told(self.get(url))), (400, None, over), url)
        # A door that is none, a service that is none (removed while its button stood on a page) or is off.
        self.assertEqual(self.start("test").status_code, 400)
        self.assertEqual(self.start("").status_code, 400)
        gone = "This server no longer uses that sign-in service."
        self.assertEqual(self.told(self.get("/opendmtq/sso/start?door=site&provider=none")), gone)
        with admin.core.db() as con:
            providers.turn(con, self.p.id, False)
        self.assertEqual(self.told(self.start()), "Sign-in with Office is off now.")
        # A person whom the rules let in nowhere: by their own name there, which is in no address.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"on": True, "rules": {"default": "refuse"}})
        no = self.there_and_back(self.start())
        self.assertEqual((no.status_code, self.told(no)), (403, "sena of Office may not sign in to this server."))
        # They may have another account there, which the service is asked for: beside the way back, and at the admin pages' form.
        other = f"/opendmtq/sso/start?provider={self.p.id}&door=%s&next=%s&other=1"
        self.assertIn(other % ("site", "%2Fopendmtq%2Fsongs.php"), html.unescape(self.there_and_back(self.start(next="/opendmtq/songs.php")).get_data(as_text=True)))
        form = html.unescape(self.get(self.there_and_back(self.start("admin")).location).get_data(as_text=True))
        self.assertIn("other=1", form)
        self.assertIn("Sign in with another account", form)
        # One that does not answer: told, kept in its record once with what its words take, and the figures count every one.
        with admin.core.db() as con:
            providers.change(con, self.p.id, {"settings": {"issuer": "http://127.0.0.1:9/x"}, "secrets": {"client_secret": "s3cret"},
                                                       "links": "keep"})
        for _ in range(2):
            no = self.start()
            self.assertEqual((no.status_code, self.told(no)),
                             (503, "You cannot sign in with Office right now. Sign in with this server's ID and password, or try again in a moment."))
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
        self.assertEqual((opened.status_code, sorted(hidden(opened)), hidden(opened)["key"]), (200, ["fit", "key"], ""))
        self.assertIn("location.hash", opened.get_data(as_text=True))
        # In its maker's language where the browser has none chosen here, and the pages after it too.
        first = admin.app.test_client()
        for browser, asked, says in ((first, "?lang=ko", "링크를 여는 중"), (first, "", "링크를 여는 중"), (first, "?lang=en", "링크를 여는 중"),
                                     (admin.app.test_client(), "?lang=<b>", "Opening the link")):
            self.assertIn(says, browser.get("/opendmtq/sso/open" + asked).get_data(as_text=True), asked)
        key = made_for["url"].split("#")[1]
        tried = self.there_and_back(self.opens(key))
        self.assertEqual(tried.status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(handoff.trial_result(con, made_for["result"])["who"], "sena")
        self.assertEqual(self.one("SELECT COUNT(*) FROM SiteUser"), 0)
        self.assertEqual(self.opens(key).status_code, 400)
        # A trial that cannot even begin: the sheet that waits for it is told too.
        with admin.core.db() as con:
            made_for = handoff.open_once(con, HOME, "trial", self.p.id)
        with mock.patch.object(oidc, "discover_for_sign_in", side_effect=SignInError("timeout", address="x", seconds=10)):
            self.assertEqual(self.opens(made_for["url"].split("#")[1]).status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(handoff.trial_result(con, made_for["result"])["why"], "timeout")
            con.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('mina', 'pbkdf2_sha256$x', '', 1)")
            link = handoff.open_once(con, HOME, "link", self.p.id, "mina")["url"].split("#")[1]
        for _ in range(2):
            # Whatever reads a message's links opens it, and posts the key as the page does: it is still there.
            asks = self.opens(link)
            self.assertEqual((asks.status_code, asks.location), (200, None))
        self.assertIn("mina", asks.get_data(as_text=True))
        named = self.there_and_back(self.post("/opendmtq/sso/open", hidden(asks)))
        linked = self.post("/opendmtq/sso/open", buttons(named)[0][0])
        self.assertEqual(linked.status_code, 200)
        with admin.core.db() as con:
            self.assertEqual(links.account_of(con, self.p.id, "person-1"), "mina")
        self.assertEqual(self.opens(link, go="1").status_code, 400)
        for key in ("", "x", "x" * 5000):
            self.assertEqual(self.opens(key).status_code, 400)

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
                    self.opens(key, home=at)
                out = self.get(f"{at}/opendmtq/sso/out?door={door}")
                self.assertTrue(out.location.startswith(self.there.issuer + "/logout?"), out.location)
                sent = query(out.location)
                self.assertEqual((sent["client_id"], sent["post_logout_redirect_uri"]), ("opendmtq", HOME + "/opendmtq/sso/callback/keycloak"))
                self.assertEqual(self.get(HOME + "/opendmtq/sso/callback/keycloak?state=" + sent["state"]).location, page)
                # Once: signed out there.
                self.assertFalse(self.get(f"{at}/opendmtq/sso/out?door={door}").location.startswith("http"))
        # An address in the state that is not the server PC's own.
        import base64
        for other in ("https://elsewhere.example.com", "x"):
            state = "signed-out.site." + base64.urlsafe_b64encode(other.encode()).decode().rstrip("=")
            self.assertEqual(self.get("/opendmtq/sso/callback/keycloak?state=" + state).location, "/opendmtq/login.php")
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

        def check(_db, provider, login, password, until=None, limit=None):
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

    def test_the_sites_question_of_a_new_id(self):
        # SSO-043: whether a directory knows the ID that a player wants: answered to this server's own signature for that question alone,
        # for an ID and the account it is for.
        with admin.core.db() as con:
            key = metrics.internal_key(lambda: con)

        def ask(body, what="sso-known", where="known"):
            """The question as the site posts it, signed for what."""
            sent, now = json.dumps(body).encode(), int(time.time())
            says = f"{what}:{now}:{hashlib.sha256(sent).hexdigest()}"
            mark = hmac.new(key.encode(), says.encode(), hashlib.sha256).hexdigest()
            answer = self.browser.post(f"/opendmtq/sso/{where}", data=sent, headers={"X-OpenDMTQ-Internal": f"{now}:{mark}"})
            return answer.status_code, answer.get_json()

        with mock.patch.object(handoff, "known_elsewhere", return_value=True) as known:
            self.assertEqual(ask({"login": "mina", "account": "sol"}), (200, {"known": True}))
            self.assertEqual((known.call_args.args[1:], known.call_args.kwargs), (("mina", "sol"), {"owner": admin.core.ADMIN_USER}))
            known.reset_mock()
            self.assertEqual(ask({"login": "mina", "account": "sol"}, "sso-check")[0], 403)
            self.assertEqual(ask({"login": "a", "password": "b", "door": "site", "address": ""}, "sso-known", "check")[0], 403)
            for wrong in ({"login": "mina"}, {"login": "mina", "account": None}, ["mina", "sol"], "mina", 3, None):
                self.assertEqual(ask(wrong)[0], 400, wrong)
            self.assertEqual(self.browser.get("/opendmtq/sso/known").status_code, 405)
            known.assert_not_called()
        self.assertEqual(ask({"login": "mina", "account": ""}), (200, {"known": False}))

    def test_what_the_logs_have(self):
        # SSO-044: the request log has the path of a callback, not the service's one-time code.
        record = logging.LogRecord("gunicorn.access", logging.INFO, "", 0, '"%(r)s" %(s)s', None, None)
        record.args = {"r": "GET /opendmtq/sso/callback/keycloak?state=s&code=c HTTP/1.1", "U": "/opendmtq/sso/callback/keycloak", "q": "state=s&code=c", "s": 302}
        self.assertTrue(all(f.filter(record) for f in logging.getLogger("gunicorn.access").filters))
        self.assertEqual(record.getMessage(), '"GET /opendmtq/sso/callback/keycloak HTTP/1.1" 302')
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
                        "/opendmtq/sso/callback/keycloak?state=" + query(left.location)["state"] + "&code=c"):
                answer = self.get(url)
                self.assertIn(answer.status_code, (302, 503), url)
            self.assertEqual(self.opens("x").status_code, 503)


if __name__ == "__main__":
    unittest.main()
