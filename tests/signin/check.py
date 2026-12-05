#!/usr/bin/env python3
"""Signing in through the sign-in services tests/signin/run.sh started, Keycloak, OpenLDAP and Samba as an Active Directory
domain controller, at the doors of a server it started beside them. A browser (its redirects, cookies and forms) goes through
the server's one port over HTTPS; an ID and a password go to the admin service as the server's own pages send them.

Usage: check.py sign-in                 every way in and every refusal (SSO-055 to SSO-059, SSO-062, SSO-063)
       check.py speed NAME              how long the owner and an account of this server's own wait now, while others try the
                                        services (SSO-064); kept in /out under NAME
       check.py away                    guesses at an account while the directories are stopped (SSO-048)
       check.py back                    the services that answer again sign in again
       check.py compare                 the times of every speed NAME side by side, and whether the services held anyone up
Runs in the tools image, with the server's data folder at /data, the certificates at /tls and what the run keeps at /out."""

import hashlib
import hmac
import html
import http.cookiejar
import json
import os
import re
import secrets
import ssl
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from opendmtq_tools import metrics, owner, shared
from opendmtq_tools.data import db as data_db
from opendmtq_tools.data import settings as data_settings
from opendmtq_tools.signin import errors, events, flows, handoff, links, presets, providers, trial
from opendmtq_tools.signin import owner as services

# The server as its players reach it (a host install has no HTTPS of its own), and as a browser on the server PC may.
HOST = os.environ["PUBLIC_HOST"]
HOME, LOCAL = os.environ.get("SCHEME", "https") + "://" + HOST, "http://localhost:" + HOST.rpartition(":")[2]
# The test authority's folder, and the one for what run.sh looks at.
TLS, OUT = os.environ.get("TLS", "/tls"), os.environ.get("OUT", "/out")
# The admin service itself, which the server's own pages ask.
ADMIN = os.environ["ADMIN_URL"]
OWNER, OWNER_PASSWORD = "admin", os.environ["ADMIN_PASSWORD"]
# Everyone's password at every service.
PASSWORD = os.environ["PEOPLES_PASSWORD"]
# An account of this server's own, and its password.
FRIEND, FRIEND_PASSWORD = "friend", "friends-own-pass"
# A wrong password that the logs are looked through for.
WRONG = "not-their-pass-" + secrets.token_hex(4)

with open(TLS + "/ca.pem", encoding="ascii") as f:
    CA = f.read()
with open(TLS + "/other.pem", encoding="ascii") as f:
    OTHER_CA = f.read()
# A server's own authority beside it, where it has one: a browser of its people trusts both.
TRUSTED = CA
OWN_CA = os.path.join(os.environ.get("OPENDMTQ_HTTPS", "/srv/https"), "ca.crt")
if os.path.isfile(OWN_CA):
    with open(OWN_CA, encoding="ascii") as f:
        TRUSTED += f.read()

KEYCLOAK = "https://id.example.test"
LDAP = "ldaps://ldap.example.test"
AD = "ldaps://dc1.ad.example.test"

failures = 0


def check(what, good, got=""):
    """One line of the result."""
    global failures
    failures += not good
    print(f"{'PASS' if good else 'FAIL'} {what}" + ("" if good else f": {got}"), flush=True)


def database():
    """The server's database, as its own parts open it."""
    return data_db.connect(data_settings.parse_env({"OPENDMTQ_DB": os.environ.get("OPENDMTQ_DB", "/data/dmtq.db3"), **{
        k: v for k, v in os.environ.items() if k.startswith("DATABASE_")}}))


def keep(name, *values):
    """Values that must be in no log, for run.sh to look for: a line each."""
    with open(f"{OUT}/{name}", "a", encoding="utf-8") as f:
        f.writelines(v + "\n" for v in values if v)


# ------------------------------------------------------------------------------------------------ a browser

class Stays(urllib.request.HTTPRedirectHandler):
    """Every redirect is an answer to look at."""

    def redirect_request(self, *_):
        """None followed."""
        return None


class Answer:
    """What a browser was answered: status, to (the address it is sent to), text, headers."""

    def __init__(self, r):
        self.status, self.headers, self.to = r.status, r.headers, r.headers.get("Location", "")
        self.text = r.read().decode("utf-8", "replace")

    @property
    def query(self):
        """The query of the address it is sent to."""
        return query(self.to)

    def form(self):
        """The page's first form: (where it goes, its hidden fields)."""
        at = re.search(r'<form[^>]*\baction="([^"]*)"', self.text)
        fields = {}
        for tag in re.findall(r"<input\b[^>]*>", self.text[at.start():].partition("</form>")[0] if at else ""):
            if 'type="hidden"' in tag:
                value = re.search(r'\bvalue="([^"]*)"', tag)
                fields[re.search(r'\bname="([^"]*)"', tag).group(1)] = html.unescape(value.group(1)) if value else ""
        return (html.unescape(at.group(1)) if at else ""), fields

    def __repr__(self):
        return f"{self.status} " + (self.to or re.sub(r"<[^>]+>|\s+", " ", self.text)[:300])


def query(url):
    """An address's query as a dict."""
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


class Browser:
    """One browser with its own cookies, which trusts the test authority."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), Stays(),
                                                  urllib.request.HTTPSHandler(context=ssl.create_default_context(cadata=TRUSTED)))

    def go(self, url, form=None, **headers):
        """An address of this server's (a path: at HOME) or of anyone's; with form, sent as one."""
        url = HOME + url if url.startswith("/") else url
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        if data is not None:
            headers.setdefault("Origin", "://".join(urllib.parse.urlsplit(url)[:2]))
        try:
            return Answer(self.opener.open(urllib.request.Request(url, data, headers), timeout=30))
        except urllib.error.HTTPError as e:
            return Answer(e)

    def cookie(self, name):
        """A cookie's value, None without it."""
        return next((c.value for c in self.jar if c.name == name), None)


def at_keycloak(browser, url, who, password=PASSWORD):
    """A browser at Keycloak: its form filled in, or gone through where it knows the browser. The answer that leaves it, or the
    page it stays on."""
    page = browser.go(url)
    if page.status == 200 and "kc-form-login" in page.text:
        page = browser.go(page.form()[0], {"username": who, "password": password})
    return page


def asked_again(browser, url, who):
    """A browser Keycloak knows, sent there for another account: (whom its form asks about, the answer that leaves it once who is
    signed in by the button that empties the form)."""
    page = browser.go(url)
    known = re.search(r'id="kc-attempted-username" value="([^"]*)"', page.text)
    again = re.search(r"""id="reset-login"[^>]*onclick="location\.href='([^']+)'""", page.text)
    if again:
        page = browser.go(urllib.parse.urljoin(KEYCLOAK, html.unescape(again.group(1))))
        while page.to.startswith(KEYCLOAK):
            page = browser.go(page.to)
    back = browser.go(page.form()[0], {"username": who, "password": PASSWORD}) if "kc-form-login" in page.text else page
    keep("codes", back.query.get("code"))
    return (known.group(1) if known else ""), back


def leave(provider, door, browser, home=HOME, **more):
    """The service's button pressed at a door: the answer that sends the browser there."""
    answer = browser.go(f"{home}/opendmtq/sso/start?" + urllib.parse.urlencode({"provider": provider.id, "door": door, **more}))
    if answer.to.startswith(HOME + "/opendmtq/sso/start?"):
        # Begun at another address of this server's: once to its own.
        answer = browser.go(answer.to)
    return answer


def there(provider, door, who, browser=None, home=HOME, password=PASSWORD, **more):
    """The same, and signed in there: (the browser, the answer that brings it back with its code)."""
    browser = browser or Browser()
    away = leave(provider, door, browser, home, **more)
    back = at_keycloak(browser, away.to, who, password) if away.to.startswith(KEYCLOAK) else away
    keep("codes", back.query.get("code"))
    return browser, back


def through(provider, door, who, browser=None, home=HOME, **more):
    """The whole way: (the browser, what this server answers it once it is back)."""
    browser, back = there(provider, door, who, browser, home, **more)
    return browser, browser.go(back.to) if back.to.startswith(HOME) else back


def told(browser, answer):
    """What a person reads of a sign-in that did not go through: on the page they stand on, or above the form of the admin
    pages' sign-in page; "" where there is no such word."""
    page = browser.go(answer.to) if answer.to.startswith(("/opendmtq/admin/login?", LOCAL)) else answer
    said = re.search(r'<p class="(?:error|land-why)" role="alert">(.*?)</p>', page.text, re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", said.group(1))) if said else ""


# What a person reads for what is theirs to know, and for the rest.
OVER = "This sign-in took too long, or was begun in another browser."
NOT_FINISHED = "The sign-in at Office could not be finished. The server's owner sees why on the Sign-in page."
NOT_ANSWERING = "You cannot sign in with Office right now. Sign in with this server's ID and password, or try again in a moment."


def opens(browser, key, home=HOME, **more):
    """A one-time address opened in a browser, as its page does: the page first, then its own form with what came behind the #."""
    sent = browser.go(home + "/opendmtq/sso/open").form()[1]
    return browser.go(home + "/opendmtq/sso/open", {**sent, "key": key, **more})


def at_site(browser, hand):
    """The page that brings a browser on to the players' site, its form's one-time sign-in used there: whom the site knows it
    as, "" for nobody."""
    to, form = hand.form()
    if to != "/opendmtq/login.php" or set(form) != {"once", "next"}:
        return repr(hand)
    browser.go("/opendmtq/login.php?once=" + form["once"])
    page = browser.go("/opendmtq/me.php")
    return next((name for name in accounts() if re.search(rf">\s*{re.escape(name)}\s*<", page.text)), "")


# ------------------------------------------------------------------------------------------------ this server

def accounts():
    """Every account here: {its ID: whether it has admin rights}."""
    with database() as con:
        return {name: bool(admin) for name, admin in con.rows("SELECT name, admin FROM SiteUser ORDER BY name")}


def linked(provider):
    """The accounts a service's people have, by what they were last called there."""
    with database() as con:
        return {name: account for name, account in con.rows("SELECT name, account FROM IdentityLink WHERE provider = ?", (provider.id,))}


def last(provider):
    """The newest line of a service's record: (door, outcome, why, who)."""
    with database() as con:
        line = events.listed(con, provider.id, 1)
    return tuple(line[0][k] for k in ("door", "outcome", "why", "who")) if line else None


def add(preset, name, answers, secrets_=None, on=True, **more):
    """A service added as the admin pages' sheet does it, from what its preset asks."""
    with database() as con:
        return providers.add(con, {"kind": presets.preset(preset)["kind"], "name": name, "on": on, "secrets": secrets_ or {},
                                   "settings": presets.fill(preset, {"ca": CA, **answers}), **more})


def change(provider, **fields):
    """A service changed as the admin pages do it."""
    with database() as con:
        return providers.change(con, provider.id, fields)


def turn(provider, on):
    """A service switched on or off."""
    with database() as con:
        return providers.turn(con, provider.id, on)


def tried(provider, **more):
    """The service's test, as its page runs it: {step: (state, why)}."""
    with database() as con:
        got = trial.run(con, provider.kind, {}, provider, handoff.return_url(HOME, provider.key), **more)
    return {s["key"]: (s["state"], s["why"]) for s in got["steps"]}


def tile(provider, base=HOME, test=False):
    """What the Sign-in page says of a service at an address of this server's (owner.STATES), after its button "test" with test."""
    with database() as con:
        if test:
            services.test(con, {}, provider.id, base)
        return services.state_of(services.row(con, providers.one(con, provider.id), base))


def ask(login, password, door="site"):
    """An ID and a password that no account here has, asked as the site's sign-in page asks: the admin service's answer."""
    body = json.dumps({"login": login, "password": password, "door": door, "address": "203.0.113.9"}).encode()
    with database() as con:
        key = metrics.internal_key(lambda: con)
    now = int(time.time())
    sign = hmac.new(key.encode(), f"sso-check:{now}:{hashlib.sha256(body).hexdigest()}".encode(), hashlib.sha256).hexdigest()
    try:
        with urllib.request.urlopen(urllib.request.Request(ADMIN + "/opendmtq/sso/check", body, {
                "Content-Type": "application/json", "X-OpenDMTQ-Internal": f"{now}:{sign}"}), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"outcome": f"HTTP {e.code}", "why": e.read().decode("utf-8", "replace")[:200], "account": ""}


def said(login, password=PASSWORD, door="site"):
    """The same as (outcome, why, account)."""
    got = ask(login, password, door)
    return got["outcome"], got["why"], got["account"]


# ------------------------------------------------------------------------------------------------ the services' own side

class KeycloakAdmin:
    """Keycloak's own administration, for what happens to a person there."""

    def __init__(self):
        self.browser = Browser()
        token = json.loads(self.browser.go(KEYCLOAK + "/realms/master/protocol/openid-connect/token", {
            "grant_type": "password", "client_id": "admin-cli", "username": "admin", "password": PASSWORD}).text)
        self.auth = "Bearer " + token["access_token"]

    def call(self, method, path, value=None):
        """One call of its API."""
        r = urllib.request.Request(KEYCLOAK + "/admin/realms/main" + path, json.dumps(value).encode() if value is not None else None,
                                   {"Authorization": self.auth, "Content-Type": "application/json"}, method=method)
        with self.browser.opener.open(r, timeout=30) as answer:
            text = answer.read()
        return json.loads(text) if text else None

    def user(self, name):
        """A person as Keycloak has them."""
        return self.call("GET", "/users?exact=true&username=" + name)[0]

    def set(self, name, **fields):
        """A person changed."""
        here = self.user(name)
        self.call("PUT", "/users/" + here["id"], {**here, **fields})

    def in_group(self, name, group, there_now):
        """A person put into a group of the first level, or taken out of it."""
        at = next(g["id"] for g in self.call("GET", "/groups") if g["name"] == group)
        self.call("PUT" if there_now else "DELETE", f"/users/{self.user(name)['id']}/groups/{at}")


def directory(url, user, password=PASSWORD):
    """A directory's own administrator on a connection, or somebody else."""
    import ldap3
    server = ldap3.Server(url, tls=ldap3.Tls(ca_certs_file=TLS + "/ca.pem", validate=ssl.CERT_REQUIRED), get_info=ldap3.NONE)
    return ldap3.Connection(server, user, password, auto_bind=True, raise_exceptions=True)


def direct(url, user, password=PASSWORD):
    """Whether a directory takes a person's password from another program than this server."""
    from ldap3.core.exceptions import LDAPException
    try:
        directory(url, user, password).unbind()
        return True
    except LDAPException:
        return False


# ------------------------------------------------------------------------------------------------ Keycloak

def rules(regulars):
    """The rules of all three, with what each calls the group within the players' one."""
    return {"rules": [{"group": "opendmtq-admins", "role": "admin"}, {"group": "players", "role": "player"},
                      {"group": regulars, "role": "player"}], "default": "refuse"}


def add_keycloak(name="Office", client="opendmtq", secret="opendmtq-client-secret", on=True, **more):
    """Keycloak's realm as a service here."""
    return add("keycloak", name, {"address": KEYCLOAK, "realm": "main", "client_id": client, **more.pop("answers", {})},
               {"client_secret": secret} if secret else {}, on, rules=rules("/players/regulars"), **more)


def keycloak_ways_in(office):
    """SSO-055, SSO-058: every door through Keycloak."""
    # The players' site.
    browser, hand = through(office, "site", "sena", next="/opendmtq/ranking.php")
    who = at_site(browser, hand)
    check("Keycloak, site: a person of the admins' group signs in, and the site knows them by a new account with admin rights",
          who == "sena" and accounts().get("sena") is True, f"{who!r}, {accounts()}, {hand!r}")
    check("Keycloak, site: the page to go on to came with them", hand.form()[1].get("next") == "/opendmtq/ranking.php", hand.form())
    browser, hand = through(office, "site", "juno")
    check("Keycloak, site: a person of a group within a group signs in as a player", at_site(browser, hand) == "juno"
          and accounts().get("juno") is False, f"{accounts()}, {hand!r}")
    _, again = through(office, "site", "sena")
    check("Keycloak, site: the second sign-in is the same account", again.status == 200 and "sena-2" not in accounts()
          and linked(office) == {"sena": "sena", "juno": "juno"}, f"{again!r}, {linked(office)}")
    # A client of the realm that has no secret, with the challenge alone.
    public = add_keycloak("Without a secret", "opendmtq-public", "")
    browser, hand = through(public, "site", "sena")
    check("Keycloak, site: a client without a secret; a person whose ID is taken gets the next one", at_site(browser, hand) == "sena-2",
          f"{accounts()}, {hand!r}")
    # A client whose groups are in the userinfo alone.
    apart = add_keycloak("Groups apart", "groups-apart", "groups-apart-secret")
    _, back = through(apart, "site", "hara")
    check("Keycloak, site: the groups read from the userinfo", back.status == 200 and linked(apart).get("hara") == "hara", f"{back!r}")
    for p in (public, apart):
        with database() as con:
            providers.remove(con, p.id)
    # The admin pages.
    browser, back = through(office, "admin", "sena", next="/opendmtq/admin/accounts")
    page = browser.go("/opendmtq/admin/accounts")
    check("Keycloak, admin pages: signed in, on the page asked for", (back.status, back.to) == (302, "/opendmtq/admin/accounts")
          and page.status == 200, f"{back!r}, {page.status}")
    browser, back = through(office, "admin", "juno")
    words = told(browser, back)
    check("Keycloak, admin pages: a player is told so on the sign-in page", words == "juno of Office has no admin rights on this server."
          and back.to.startswith("/opendmtq/admin/login?"), f"{back!r}, {words}")
    # The same on the server PC's localhost, which goes over the server's own address and comes back.
    browser, back = through(office, "admin", "sena", home=LOCAL)
    key = back.to.partition("#")[2]
    check("Keycloak, admin pages: begun at localhost, the browser comes back there", back.to.startswith(LOCAL + "/opendmtq/sso/open#")
          and len(key) > 20, repr(back))
    stranger = opens(Browser(), key, LOCAL)
    check("Keycloak, admin pages: its key signs in no other browser", stranger.status == 400, repr(stranger))
    _, back = through(office, "admin", "sena", browser, LOCAL)
    opened = opens(browser, back.to.partition("#")[2], LOCAL)
    check("Keycloak, admin pages: it signs in the browser it was begun in, at localhost", (opened.status, opened.to) == (302, "/opendmtq/admin/")
          and any(c.name == "session" and c.domain.startswith("localhost") for c in browser.jar), repr(opened))
    # The PC client, which listens on its own PC.
    verifier = secrets.token_urlsafe(48)
    challenge = flows.challenge_of(verifier)
    _, back = through(office, "launcher", "juno", port=51234, challenge=challenge)
    code = back.query.get("code", "")
    with database() as con:
        kept = json.loads(con.value("SELECT value FROM ShownOnce WHERE kind = ? AND token_hash = ?",
                                    (handoff.CODE_KIND, shared.token_hash(code))) or "{}")
    check("Keycloak, PC client: its browser goes to the port it listens on with a code for its challenge",
          back.to.startswith("http://127.0.0.1:51234/done?") and kept == {"account": "juno", "provider": office.id, "challenge": challenge},
          f"{back!r}, {kept}")


def keycloak_one_time(office):
    """SSO-058: a trial sign-in, an account linked by its address, and signing out there."""
    off = turn(office, False)
    with database() as con:
        once = handoff.open_once(con, HOME, "trial", off.id)
    browser, before = Browser(), (accounts(), linked(office))
    away = opens(browser, once["url"].partition("#")[2])
    back = at_keycloak(browser, away.to, "mina")
    keep("codes", back.query.get("code"))
    tried = browser.go(back.to)
    with database() as con:
        got = handoff.trial_result(con, once["result"])
    check("Keycloak: a trial sign-in through a service that is off says who it was and what the rules make of them, and changes nothing",
          got is not None and (got["who"], got["why"], got["role"], got["claims"].get("email")) == ("mina", "rules_refuse", "refuse", "mina@example.test")
          and (accounts(), linked(office)) == before, f"{got}, {away!r}, {back!r}")
    # Somebody else there, from the page it ended on.
    to, fields = tried.form()
    known, back = asked_again(browser, browser.go(to, fields).to, "juno")
    browser.go(back.to)
    with database() as con:
        got = handoff.trial_result(con, once["result"])
    check("Keycloak: the same trial with another account", known == "mina" and got is not None and (got["who"], got["role"]) == ("juno", "player")
          and (accounts(), linked(office)) == before, f"{known!r}, {got}, {back!r}")
    turn(office, True)
    # An account's address, opened in the browser of somebody who is signed in there and has an account here: Keycloak asks who it
    # is all the same, and the address is still good when it was them.
    with database() as con:
        once = handoff.open_once(con, HOME, "link", office.id, FRIEND)
    key = once["url"].partition("#")[2]
    browser, _ = through(office, "site", "juno")
    asks = opens(browser, key)
    known, back = asked_again(browser, opens(browser, key, go="1").to, "juno")
    taken = browser.go(back.to)
    check("Keycloak: an account's address asks who it is, also in a browser that is signed in there", FRIEND in asks.text and known == "juno"
          and told(browser, taken) == "juno of Office signs in to the account juno already. The server's owner can take that link away first."
          and linked(office).get("juno") == "juno", f"{known!r}, {told(browser, taken)!r}, {taken!r}")
    # Another account from that page: named with the account before anything is linked, and linked by the button.
    to, fields = taken.form()
    known, back = asked_again(browser, browser.go(to, fields).to, "hara")
    named = browser.go(back.to)
    rows = dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", named.text.partition("</main>")[0]))
    before = linked(office).get("hara")
    done = browser.go(named.form()[0], named.form()[1])
    check("Keycloak: whoever signs in is named before the account is linked to them", named.status == 200 and before is None
          and (rows.get("Office"), rows.get("ID on this server")) == ("hara", FRIEND), f"{named!r}, {rows}, {before}")
    check("Keycloak: the account is linked by the button on that page", done.status == 200 and linked(office).get("hara") == FRIEND
          and f"hara of Office is linked to the account {FRIEND}." in done.text, f"{done!r}, {linked(office)}")
    used = opens(Browser(), key, go="1")
    check("Keycloak: the address works once", used.status == 400, repr(used))
    browser, hand = through(office, "site", "hara")
    check("Keycloak: they sign in to that account from then on", at_site(browser, hand) == FRIEND, repr(hand))
    # Another account's address, opened by someone who has one.
    with database() as con:
        once = handoff.open_once(con, HOME, "link", office.id, "juno")
    browser = Browser()
    back = at_keycloak(browser, opens(browser, once["url"].partition("#")[2], go="1").to, "hara")
    keep("codes", back.query.get("code"))
    done = browser.go(back.to)
    check("Keycloak: another account's address takes nobody from the account they have", FRIEND in told(browser, done)
          and linked(office).get("hara") == FRIEND and linked(office).get("juno") == "juno", f"{done!r}, {linked(office)}")
    # Signed out there too: the next one at that browser types their own ID.
    change(office, settings={"sign_out_there": True})
    browser, _ = through(office, "site", "juno")
    away = browser.go("/opendmtq/sso/out?door=site")
    page = browser.go(away.to) if away.to.startswith(KEYCLOAK) else away
    if page.status == 200 and "confirm" in page.text.lower():
        # Asked whether they really want to, where the service was given no ID token to tell whose session it is.
        page = browser.go(urllib.parse.urljoin(KEYCLOAK, page.form()[0]), {**page.form()[1], "confirmLogout": "Logout"})
    home = browser.go(page.to) if page.to.startswith(HOME) else page
    form = browser.go(leave(office, "site", browser).to)
    check("Keycloak: signed out there too, and back on the site's sign-in page", home.to == "/opendmtq/login.php"
          and "kc-form-login" in form.text, f"{away!r}, {page!r}, {home!r}, {form!r}")
    change(office, settings={"sign_out_there": False})


def keycloak_refusals(office):
    """SSO-056: what does not go through."""
    browser, back = through(office, "site", "mina")
    check("Keycloak: a person in no allowed group is told so and gets no account", told(browser, back) == "mina of Office may not sign in to this server."
          and "mina" not in accounts() and last(office) == ("site", "not_allowed", "rules_refuse", "mina"), f"{back!r}, {last(office)}")
    # Signed in there as mina, the browser comes straight back with her; asked for another account, Keycloak shows its form, from
    # which a person gets to one by its own button.
    _, again = through(office, "site", "nobody", browser)
    page = browser.go(leave(office, "site", browser, other=1).to)
    anew = re.search(r"'(/realms/[^']*/restart[^']*)'", page.text)
    back = at_keycloak(browser, browser.go(KEYCLOAK + html.unescape(anew.group(1))).to, "sena") if anew else page
    who = at_site(browser, browser.go(back.to)) if back.to.startswith(HOME) else repr(back)
    check("Keycloak: asked for another account it asks who signs in, and another person does", "mina" in told(browser, again)
          and "kc-form-login" in page.text and who == "sena", f"{again!r}, {page!r}, {who}")
    _, stays = there(office, "site", "dain")
    check("Keycloak: a person switched off there stays there", stays.status == 200 and not stays.to and "disabled" in stays.text.lower(), repr(stays))
    _, stays = there(office, "site", "sena", password=WRONG)
    check("Keycloak: so does one with a wrong password", stays.status == 200 and not stays.to, repr(stays))
    # Nobody signed in there and no form shown (prompt=none): the service's own way of saying that it came to nothing.
    browser = Browser()
    back = browser.go(leave(office, "site", browser, next="/opendmtq/song.php?id=1").to + "&prompt=none")
    came = browser.go(back.to)
    check("Keycloak: ended there by the person: told so, with the way back to the page they were going to", back.query.get("error") == "login_required"
          and told(browser, came) == "The sign-in at Office was cancelled."
          and 'href="/opendmtq/login.php?next=%2Fopendmtq%2Fsong.php%3Fid%3D1"' in came.text, f"{back!r}, {came!r}")
    # The address they came back to, again, in another browser, and with another state or another code.
    browser, back = there(office, "site", "juno")
    other = Browser().go(back.to)
    check("Keycloak: the address back opened in another browser signs nobody in", told(browser, other) == OVER, repr(other))
    good = browser.go(back.to)
    check("Keycloak: the address back signs in the browser it was begun in", good.status == 200 and "once" in good.form()[1], repr(good))
    again = browser.go(back.to)
    check("Keycloak: and not a second time", told(browser, again) == OVER, repr(again))
    browser, back = there(office, "site", "juno")
    parts = back.query
    for what, changed in (("a wrong state", {**parts, "state": parts["state"][::-1]}), ("no state", {k: v for k, v in parts.items() if k != "state"})):
        answer = browser.go("/opendmtq/sso/callback/keycloak?" + urllib.parse.urlencode(changed))
        check(f"Keycloak: {what} signs nobody in", told(browser, answer) == OVER, repr(answer))
    answer = browser.go("/opendmtq/sso/callback/keycloak?" + urllib.parse.urlencode({**parts, "iss": KEYCLOAK + "/realms/master"}))
    check("Keycloak: an answer in another issuer's name signs nobody in", told(browser, answer) == NOT_FINISHED
          and last(office)[2] == "token_issuer", f"{answer!r}, {last(office)}")
    # The code of a sign-in that was used, in the next one's place.
    used = parts["code"]
    browser, back = there(office, "site", "juno")
    browser.go(back.to)
    old = back.query["code"]
    for what, code in (("a code that was used", old), ("a code of another sign-in", used)):
        browser, back = there(office, "site", "juno", browser)
        answer = browser.go("/opendmtq/sso/callback/keycloak?" + urllib.parse.urlencode({**back.query, "code": code}))
        check(f"Keycloak: {what} is refused there", told(browser, answer) == NOT_FINISHED and last(office)[2] == "code_refused",
              f"{answer!r}, {last(office)}")
    # A code Keycloak gave another program of the same office, brought here.
    another = add_keycloak("Another program", "another-server", "another-client-secret")
    _, theirs = there(another, "site", "sena")
    browser, back = there(office, "site", "juno")
    answer = browser.go("/opendmtq/sso/callback/keycloak?" + urllib.parse.urlencode({**back.query, "code": theirs.query["code"]}))
    # (Keycloak looks first at the address it was made for, which is the other program's.)
    check("Keycloak: a code made for another program is refused there", told(browser, answer) == NOT_FINISHED
          and last(office)[2] in ("code_refused", "return_refused"), f"{answer!r}, {last(office)}")
    # An answer of Keycloak's that came to another service's address, as one set up beside it could send a browser on.
    browser, back = there(office, "site", "juno")
    answer = browser.go(back.to.replace("/callback/keycloak?", "/callback/keycloak-2?"))
    check("Keycloak: an answer brought to another service's address signs nobody in", told(browser, answer) == NOT_FINISHED
          and last(office)[2] == "other_return", f"{answer!r}, {last(office)}")
    check("Keycloak: nor does it at its own address after that", told(browser, browser.go(back.to)) == OVER)
    with database() as con:
        providers.remove(con, another.id)
    # What the owner set wrong: never the person's doing, and the page says only that it does not work now.
    for what, fields, why in (
            ("a wrong client secret", {"secrets": {"client_secret": "another-" + WRONG}}, "client_wrong"),
            ("an authority this server does not trust", {"settings": {"ca": OTHER_CA}}, "tls_authority")):
        change(office, **fields)
        browser, back = there(office, "site", "juno")
        answer = browser.go(back.to) if back.to.startswith(HOME) else back
        check(f"Keycloak: {what}: the person reads that the service does not work now, the record says why",
              (answer.status, told(browser, answer)) == (503, NOT_ANSWERING) and last(office)[2] == why, f"{answer!r}, {last(office)}")
        change(office, settings={"ca": CA}, secrets={"client_secret": "opendmtq-client-secret"})
    # Every step the server takes on its own; signing in is the person's.
    got = tried(office)
    check("Keycloak: its test passes", got.pop("person")[0] == "ask" and all(state == "ok" for state, _ in got.values()), got)
    strange = add_keycloak("Return address not there", "another-server", "another-client-secret", False)
    admin = KeycloakAdmin()
    client = admin.call("GET", "/clients?clientId=another-server")[0]
    admin.call("PUT", "/clients/" + client["id"], {**client, "redirectUris": ["https://another.example.test/opendmtq/sso/callback/keycloak-2"]})
    got = tried(strange)
    check("Keycloak: its test finds a return address that is not registered there", got.get("return") == ("bad", "return_refused"), got)
    # Put to use at an address that is registered, and the server has another since; then that one is registered too.
    old = "http://old.example.test:8791"
    with database() as con:
        services.turn(con, strange.id, True, old)
    seen = [tile(strange, old), tile(strange), tile(strange, test=True)]
    admin.call("PUT", "/clients/" + client["id"], {**client, "redirectUris": [handoff.return_url(HOME, strange.key)]})
    seen += [tile(strange, test=True), tile(strange)]
    check("Keycloak: its tile says that this server's address is another than the one there, until a test finds it registered",
          seen == ["on", "address", "address", "on", "on"], seen)
    admin.call("PUT", "/clients/" + client["id"], client)
    with database() as con:
        providers.remove(con, strange.id)


def keycloak_people_change(office):
    """SSO-057: a person renamed there, their rights taken there, switched off there."""
    admin = KeycloakAdmin()
    admin.set("juno", username="juno.moved", email="juno.moved@example.test", lastName="Moved")
    try:
        browser, hand = through(office, "site", "juno.moved")
        check("Keycloak: a person renamed there signs in to the same account", at_site(browser, hand) == "juno"
              and linked(office).get("juno.moved") == "juno" and "juno.moved" not in accounts(), f"{linked(office)}, {accounts()}, {hand!r}")
    finally:
        admin.set("juno.moved", username="juno", email="juno@example.test", lastName="Example")
    # Their session of the admin pages ends with their rights, at the first sign-in that says so.
    browser, _ = through(office, "admin", "sena")
    admin.in_group("sena", "opendmtq-admins", False)
    admin.in_group("sena", "players", True)
    try:
        again, back = through(office, "admin", "sena")
        check("Keycloak: out of the admins' group there, no admin here", "no admin rights" in told(again, back) and accounts()["sena"] is False
              and browser.go("/opendmtq/admin/accounts").status == 302, f"{back!r}, {accounts()}")
    finally:
        admin.in_group("sena", "opendmtq-admins", True)
        admin.in_group("sena", "players", False)
    _, hand = through(office, "site", "sena")
    check("Keycloak: back in it, an admin again", hand.status == 200 and accounts()["sena"] is True, f"{hand!r}")
    # Signed in and back with a code, and switched off there before this server asks: Keycloak gives no token for them.
    browser, back = there(office, "site", "sena")
    admin.set("sena", enabled=False)
    try:
        answer = browser.go(back.to)
        check("Keycloak: switched off there on the way back, not signed in", told(browser, answer) == NOT_FINISHED, f"{answer!r}, {last(office)}")
    finally:
        admin.set("sena", enabled=True)


# ------------------------------------------------------------------------------------------------ the directories

def ldap_people(library):
    """SSO-059: OpenLDAP's people at a door with an ID and a password."""
    for login, password, want in (
            ("sena", PASSWORD, ("ok", "", "sena-3")),
            ("SENA", PASSWORD, ("ok", "", "sena-3")),
            ("juno", PASSWORD, ("ok", "", "juno-2")),
            ("mina", PASSWORD, ("not_allowed", "rules_refuse", "")),
            ("sena", WRONG, ("wrong", "password_wrong", "")),
            ("bora", PASSWORD, ("off", "password_expired", "")),
            ("yuri", PASSWORD, ("off", "password_expired", "")),
            ("nobody-there", WRONG, ("wrong", "nobody", ""))):
        got = said(login, password)
        check(f"OpenLDAP: {login} with {'their' if password == PASSWORD else 'a wrong'} password: {want[0]} {want[1]} {want[2]}".rstrip(), got == want, got)
    check("OpenLDAP: the rights of its groups, one within another among them", (accounts().get("sena-3"), accounts().get("juno-2")) == (True, False),
          accounts())
    # Text that means something to a directory's filter is an ID like any other: it is nobody's.
    for text in ("*", "s*", ")(", "*)(uid=*", "sena)(|(uid=*", "*)(|(objectClass=*", "\\2a", "sena\\00", "(sena)", "uid=sena,ou=people,dc=example,dc=test"):
        got = said(text)
        check(f"OpenLDAP: {text!r} typed as an ID is nobody", got == ("wrong", "nobody", ""), got)
    # An empty password is taken by a directory for a reader without a name, who "signs in": it is never asked.
    before = last(library)
    check("OpenLDAP: no password signs nobody in", said("sena", "") == ("wrong", "nobody", "") and last(library) == before, (said("sena", ""), last(library)))
    for text in (WRONG + " with a space", "x" * 192, "a\nb"):
        got, now = said(text), last(library)
        check(f"OpenLDAP: what is no ID is not asked and not kept ({text[:12]!r}...)", got == ("wrong", "nobody", "") and now == before, (got, now))
    said(WRONG + "!", WRONG)
    check("OpenLDAP: a typed ID that is nobody's and has no login's form is not in the record", last(library) == ("site", "wrong", "nobody", ""), last(library))
    # Somebody who guesses at sena's password, in every way her login can be written: one less than lock her there.
    before_they_guess = said("sena")
    got = [said(login, f"{WRONG}-{n}")[1] for n, login in enumerate(["sena", "SENA", "anywhere\\sena", "sena@anywhere.example"] * 3)]
    asked = ask("sena", PASSWORD)
    check("OpenLDAP: twelve guesses at one person's password, of which four are sent on", before_they_guess[0] == "ok" and "person_tries" in got
          and got[-6:] == ["person_tries"] * 6 and (asked["why"], asked["counts"]) == ("person_tries", True) and 28 <= asked["minutes"] <= 30, (got, asked))
    check("OpenLDAP: nobody is locked there by it: the right password is taken at the directory itself", direct(LDAP, "uid=sena,ou=people,dc=example,dc=test"))
    with database() as con:
        con.execute("UPDATE SignInTry SET at = at - 1800 WHERE door = 'directory'")
    check("OpenLDAP: half an hour after the first of them the person signs in here too", said("sena") == ("ok", "", "sena-3"), said("sena"))
    # It locks after five and counts until a right one: half an hour later the count here is empty, the one there is not.
    got = [said("juno", f"{WRONG}-{n}")[1] for n in range(5)]
    with database() as con:
        con.execute("UPDATE SignInTry SET at = at - 1860 WHERE door = 'directory'")
    got += [said("juno", f"{WRONG}-{n}")[1] for n in range(5, 7)] + [said("juno")[1]]
    check("OpenLDAP: no guess is sent that could lock, however long somebody goes on", got == ["password_wrong"] * 4 + ["person_tries"] + ["person_stopped"] * 3
          and direct(LDAP, "uid=juno,ou=people,dc=example,dc=test"), got)
    check("OpenLDAP: once they have signed in there they sign in here", said("juno") == ("ok", "", "juno-2"), said("juno"))
    # Locked by what happened elsewhere: the right password is refused then, and said to be locked.
    for _ in range(5):
        direct(LDAP, "uid=hara,ou=people,dc=example,dc=test", WRONG)
    got = said("hara")
    check("OpenLDAP: locked there by wrong passwords elsewhere", got == ("off", "person_locked", ""), got)
    check("OpenLDAP: the owner's ID is never asked of a directory", said(OWNER) == ("wrong", "nobody", ""), said(OWNER))


def ldap_changes(library):
    """SSO-063: OpenLDAP's people renamed, and the ways to it set wrong."""
    con = directory(LDAP, "cn=admin,dc=example,dc=test")
    con.modify_dn("uid=juno,ou=people,dc=example,dc=test", "uid=juno.moved")
    try:
        got = said("juno.moved"), said("juno")
        check("OpenLDAP: a person renamed there signs in to the same account, by the new login", got == (("ok", "", "juno-2"), ("wrong", "nobody", "")), got)
    finally:
        con.modify_dn("uid=juno.moved,ou=people,dc=example,dc=test", "uid=juno")
    check("OpenLDAP: named as before, as before", said("juno") == ("ok", "", "juno-2"), said("juno"))
    # The groups are kept by their places: one of the same name that someone makes somewhere else makes nobody an admin.
    named = [r["group"] for r in library.rules["rules"]]
    check("OpenLDAP: a group named by its name alone is kept by its place", named == [f"cn={n},ou=groups,dc=example,dc=test" for n in (
        "opendmtq-admins", "players", "regulars")], named)
    club = "cn=opendmtq-admins,ou=services,dc=example,dc=test"
    con.add(club, "groupOfNames", {"member": "uid=juno,ou=people,dc=example,dc=test"})
    try:
        check("OpenLDAP: in another group of the admins' name, no admin here", said("juno") == ("ok", "", "juno-2") and accounts()["juno-2"] is False, accounts())
        try:
            change(library, rules=rules("regulars"))
            got = None
        except errors.BadFields as e:
            got = e.fields, {k: sorted(v) for k, v in e.choices.items()}
        check("OpenLDAP: two groups of one name: the owner is given both to choose from",
              got == ({"rules.rules.0.group": "group_twice"}, {"rules.rules.0.group": [named[0], club]}), got)
    finally:
        con.delete(club)
    typed = {"bind_password": PASSWORD}
    try:
        change(library, settings={"urls": [AD]})
        got = None
    except errors.BadFields as e:
        got = e.fields
    check("OpenLDAP: another directory's address: its reader's password is asked for again", got == {"secrets.bind_password": "secret_again"}, got)
    for what, fields, outcome, why in (
            ("over StartTLS", {"settings": {"urls": ["ldap://ldap.example.test"]}}, "ok", ""),
            ("its second address, the first stopped", {"settings": {"urls": ["ldaps://ldap.example.test:637", LDAP]}, "secrets": typed}, "ok", ""),
            ("found by the e-mail address", {"settings": {"filter": "(mail={login})"}}, "wrong", "nobody"),
            ("an authority this server does not trust", {"settings": {"ca": OTHER_CA}}, "down", "tls_authority"),
            ("the reader's password wrong", {"secrets": {"bind_password": "another-" + WRONG}}, "down", "bind_wrong"),
            ("a place that is not there", {"settings": {"base": "ou=none,dc=example,dc=test"}}, "down", "base_unknown"),
            ("another directory's address, which does not know the reader", {"settings": {"urls": [AD]}, "secrets": typed}, "down", "bind_wrong")):
        old = change(library, **fields)
        got = said("sena")
        check(f"OpenLDAP, {what}: {outcome} {why}".rstrip(), got[:2] == (outcome, why), got)
        change(old, settings=library.settings, secrets=typed)
    old = change(library, settings={"filter": "(|(uid={login})(mail={login}))"})
    got = said("sena@example.test"), said("twins@example.test")
    check("OpenLDAP: by the e-mail address too, and an address of two people is nobody's", got == (("ok", "", "sena-3"), ("wrong", "several", "")), got)
    change(old, settings=library.settings)
    got = tried(library, login="sena", password=PASSWORD)
    check("OpenLDAP: its test passes", all(state == "ok" for state, _ in got.values()), got)
    # An address that takes the connection and waits (a web server, for the rest of a question): given up after three seconds at
    # most, and the next ones are told at once, until it is asked again. (Changed on the admin pages, it would be at once too.)
    old, took = change(library, settings={"urls": ["ldaps://id.example.test:443"]}, secrets=typed), []
    for _ in range(2):
        began = time.monotonic()
        took.append((said("sena"), time.monotonic() - began))
    check("OpenLDAP, an address that never answers: given up in time, the next one told at once", [t[0][:2] for t in took] == [("down", "timeout")] * 2
          and took[0][1] < 4 and took[1][1] < 0.5, took)
    change(old, settings=library.settings, secrets=typed)
    time.sleep(10)
    check("OpenLDAP: asked again ten seconds later", said("sena") == ("ok", "", "sena-3"), said("sena"))


def ad_people(domain):
    """SSO-062: Active Directory's people."""
    for login, password, want in (
            ("sena", PASSWORD, ("ok", "", "sena-4")),
            ("Sena@AD.example.test", PASSWORD, ("ok", "", "sena-4")),
            ("juno", PASSWORD, ("ok", "", "juno-3")),
            ("mina", PASSWORD, ("not_allowed", "rules_refuse", "")),
            ("sena", WRONG, ("wrong", "password_wrong", "")),
            ("dain", PASSWORD, ("off", "person_off", "")),
            ("bora", PASSWORD, ("off", "password_expired", "")),
            ("yuri", PASSWORD, ("off", "person_expired", "")),
            ("nobody-there", WRONG, ("wrong", "nobody", "")),
            ("*", PASSWORD, ("wrong", "nobody", "")),
            (")(", PASSWORD, ("wrong", "nobody", "")),
            ("*)(sAMAccountName=*", PASSWORD, ("wrong", "nobody", "")),
            ("sena", "", ("wrong", "nobody", ""))):
        got = said(login, password)
        check(f"Active Directory: {login} with {'their' if password == PASSWORD else 'a wrong' if password else 'no'} password: "
              f"{want[0]} {want[1]} {want[2]}".rstrip(), got == want, got)
    # The same people looked up with no password, as the steps' check looks one up before anyone signs in.
    got = [tried(domain, login=login)["person"] for login in ("sena", "dain", "yuri", "bora", "nobody-there")]
    check("Active Directory: one who is looked up and may not sign in there is said to be so", got == [
          ("ok", ""), ("bad", "person_off"), ("bad", "person_expired"), ("ok", ""), ("bad", "nobody")], got)
    check("Active Directory: the rights of its groups, one within another among them", (accounts().get("sena-4"), accounts().get("juno-3")) == (True, False),
          accounts())
    # It locks after three: one of them typed at another door, so that one is sent from here.
    direct(AD, "juno@ad.example.test", WRONG)
    got = [ask("juno", f"{WRONG}-{n}", "site") for n in range(4)]
    check("Active Directory: no guess is sent that could lock, with those at other doors counted", [g["why"] for g in got]
          == ["password_wrong"] + ["person_tries"] * 3 and 29 <= got[-1]["minutes"] <= 32 and direct(AD, "juno@ad.example.test"), got)
    check("Active Directory: once they have signed in there they sign in here", said("juno") == ("ok", "", "juno-3"), said("juno"))
    for _ in range(3):
        direct(AD, "hara@ad.example.test", WRONG)
    check("Active Directory: locked there by wrong passwords elsewhere", said("hara") == ("off", "person_locked", ""), said("hara"))
    con = directory(AD, "administrator@ad.example.test")
    import ldap3
    at = "CN=Juno Example,CN=Users,DC=ad,DC=example,DC=test"
    con.modify(at, {"sAMAccountName": [(ldap3.MODIFY_REPLACE, ["juno.moved"])]})
    try:
        got = said("juno.moved")
        check("Active Directory: a person renamed there signs in to the same account", got == ("ok", "", "juno-3"), got)
    finally:
        con.modify(at, {"sAMAccountName": [(ldap3.MODIFY_REPLACE, ["juno"])]})
    said("juno")
    # Switched off there after they were here: not signed in, and the account here stays.
    con.modify("CN=Sena Example,CN=Users,DC=ad,DC=example,DC=test", {"userAccountControl": [(ldap3.MODIFY_REPLACE, ["514"])]})
    try:
        got = said("sena")
        check("Active Directory: switched off there, not signed in here; the account stays", got == ("off", "person_off", "") and "sena-4" in accounts(), got)
    finally:
        con.modify("CN=Sena Example,CN=Users,DC=ad,DC=example,DC=test", {"userAccountControl": [(ldap3.MODIFY_REPLACE, ["512"])]})
    got = tried(domain, login="sena", password=PASSWORD)
    check("Active Directory: its test passes", all(state == "ok" for state, _ in got.values()), got)


def add_library(on=True):
    """OpenLDAP as a service here."""
    return add("openldap", "Library", {"address": "ldap.example.test", "base": "ou=people,dc=example,dc=test", "bind_dn": "cn=reader,ou=services,dc=example,dc=test"},
               {"bind_password": PASSWORD}, on, rules=rules("regulars"))


def add_domain(on=True):
    """The Active Directory domain as a service here."""
    return add("ad", "Domain", {"address": "dc1.ad.example.test", "bind_dn": "reader@ad.example.test"}, {"bind_password": PASSWORD}, on, rules=rules("regulars"))


def sign_in():
    """Every way in and every refusal, one service after the other, and the two directories together."""
    with database() as con:
        con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES (?, ?, '', 0, ?)",
                    (FRIEND, owner.password_hash(FRIEND_PASSWORD), int(time.time())))
    office = add_keycloak()
    keycloak_ways_in(office)
    keycloak_one_time(office)
    keycloak_refusals(office)
    keycloak_people_change(office)
    with database() as con:
        check("no text of a sign-in kept: no sign-in under way is left, and no code, token or secret is in a row in clear",
              con.value("SELECT COUNT(*) FROM SignInEvent WHERE provider = ?", (office.id,)) > 20
              and "opendmtq-client-secret" not in json.dumps([list(r) for r in con.rows("SELECT settings, secrets FROM IdentityProvider")]))
    library = add_library()
    ldap_people(library)
    ldap_changes(library)
    # The domain alone, then both: the owner's order says who is asked first.
    turn(library, False)
    domain = add_domain()
    ad_people(domain)
    turn(library, True)
    # Both know a sena: each ID here is one directory's person.
    got = said("sena-3"), said("sena-4")
    check("two directories: an account of one is asked of that one, by the login it has there", got == (("ok", "", "sena-3"), ("ok", "", "sena-4")), got)
    # A login that both have: first whoever signed in by it last, whose password it most likely is.
    for mine, theirs in (("sena-3", "sena-4"), ("sena-4", "sena-3")):
        with database() as con:
            con.execute("UPDATE IdentityLink SET last_at = last_at - 5")
        said(mine)
        got = [said("sena") for _ in range(5)]
        check(f"two directories: a login of both is the one's who signed in by it last ({mine})", got == [("ok", "", mine)] * 5, got)
        got = said(theirs)
        check(f"two directories: the other one is locked by none of it ({theirs})", got == ("ok", "", theirs), got)
    with database() as con:
        con.execute("UPDATE IdentityLink SET last_at = NULL")
        providers.order(con, [domain.id, library.id])
    check("two directories: else the owner's order says which is asked first", said("sena") == ("ok", "", "sena-4"), said("sena"))
    check("two directories: an account with its own password is none of theirs", not asks(FRIEND) and asks("sena-4") and asks("new-here"),
          [asks(n) for n in (FRIEND, "sena-4", "new-here")])
    print(f"{failures} failed")


def asks(login):
    """Whether a typed ID goes to the directories once the accounts here did not sign it in."""
    with database() as con:
        row = con.row("SELECT name, pass FROM SiteUser WHERE name = ?", (login,))
        return handoff.asks_directories(con, login, {"name": row[0], "pass": row[1]} if row else None)


# ------------------------------------------------------------------------------------------------ how long everyone else waits

def timed(work, times):
    """How long work took, in milliseconds, each of times times; and that each did its work."""
    took, good = [], 0
    for _ in range(times):
        began = time.perf_counter()
        good += bool(work())
        took.append((time.perf_counter() - began) * 1000)
    return took, good


def owner_in():
    """The owner's own sign-in to the admin pages."""
    return Browser().go("/opendmtq/admin/login", {"name": OWNER, "password": OWNER_PASSWORD}).status == 302


def friend_in():
    """An account of this server's own at the site's sign-in page."""
    return Browser().go("/opendmtq/login.php", {"user": FRIEND, "password": FRIEND_PASSWORD, "next": "/opendmtq/"}).status in (302, 303)


def speed(name, times=40, visitors=8):
    """The owner's and an account's sign-ins one after the other, while visitors keep trying the services."""
    with database() as con:
        services = {p.name: p for p in providers.listed(con) if p.on}
    ends, waits, outcomes = threading.Event(), {"directory": [], "browser": []}, []

    def tries(n):
        """A visitor who tries again and again: most of them with an ID and a password, two with a browser."""
        browser = Browser()
        for turn_ in range(10 ** 6):
            if ends.is_set():
                break
            began = time.perf_counter()
            if n < visitors - 2:
                # (Another login each time: one that had its wrong passwords is sent to no directory.)
                outcomes.append(ask(f"nobody-{name}-{n}-{turn_}", WRONG)["outcome"])
                waits["directory"].append((time.perf_counter() - began) * 1000)
            elif "Office" in services:
                outcomes.append({302: "away", 503: "down"}.get(leave(services["Office"], "site", browser).status, "refused"))
                waits["browser"].append((time.perf_counter() - began) * 1000)
            ends.wait(0.25)

    crowd = [threading.Thread(target=tries, args=(n,)) for n in range(visitors if services else 0)]
    for t in crowd:
        t.start()
    time.sleep(1 if crowd else 0)
    out = {"name": name}
    for what, work in (("owner", owner_in), ("account", friend_in)):
        took, good = timed(work, times)
        out[what] = took
        check(f"{name}: the {what} signed in {times} times out of {times}", good == times, good)
    ends.set()
    for t in crowd:
        t.join()
    # How many came to each.
    out.update(directory=waits["directory"], browser=waits["browser"], outcomes={o: outcomes.count(o) for o in sorted(set(outcomes))})
    with open(f"{OUT}/speed-{name}.json", "w", encoding="utf-8") as f:
        json.dump(out, f)


def brief(took):
    """Milliseconds as median, 95th of a hundred and longest."""
    if not took:
        return "-"
    took = sorted(took)
    return f"{statistics.median(took):.0f} / {took[min(len(took) - 1, int(len(took) * 0.95))]:.0f} / {took[-1]:.0f}"


def away():
    """SSO-048, SSO-076: while the services are stopped, an account that has a password here too is guessed at: each try counts;
    and a browser on its way to Keycloak is told here, not by its own error page."""
    with database() as con:
        office = next(p for p in providers.listed(con) if p.name == "Office")
    browser = Browser()
    began = time.perf_counter()
    answer = leave(office, "site", browser)
    took = time.perf_counter() - began
    check("stopped: nobody is sent to Keycloak, and its tile says so", (answer.status, told(browser, answer)) == (503, NOT_ANSWERING) and took < 4
          and tile(office) == "down", f"{answer!r}, {took:.1f} s, {tile(office)}")
    with database() as con:
        library = next(p for p in providers.listed(con) if p.name == "Library")
        links.link(con, library.id, "a-person-there", FRIEND, FRIEND)
    got = [(ask(FRIEND, f"{WRONG}-{n}"), ask("sena-4", PASSWORD)) for n in range(3)]
    check("stopped: wrong tries at an account with a password here count, a person's of the directory do not",
          all((a["outcome"], a["counts"], b["outcome"], b["counts"]) == ("down", True, "down", False) for a, b in got), got)
    with database() as con:
        links.unlink(con, library.id, FRIEND)


def back():
    """The services answer again: signed in through each, within the ten seconds one that hung is left alone and a few more."""
    with database() as con:
        office = next(p for p in providers.listed(con) if p.name == "Office")
    for what, work in (("OpenLDAP", lambda: said("sena-3")[0] == "ok"), ("Active Directory", lambda: said("sena-4")[0] == "ok"),
                       ("Keycloak", lambda: through(office, "site", "sena")[1].status == 200)):
        began = time.monotonic()
        good = False
        while not good and time.monotonic() - began < 40:
            good = work()
            time.sleep(0 if good else 0.5)
        check(f"{what} signs in again {time.monotonic() - began:.0f} s after it answers again", good)


def compare():
    """Everyone's times beside the ones of the server with no service set."""
    found = []
    for file in os.listdir(OUT):
        if file.startswith("speed-"):
            with open(f"{OUT}/{file}", encoding="utf-8") as f:
                found.append((os.path.getmtime(f"{OUT}/{file}"), json.load(f)))
    runs = [run for _, run in sorted(found, key=lambda x: x[0])]
    print("milliseconds, median / 95 of 100 / longest")
    print(f"{'':24}{'the owner':>22}{'an account here':>22}{'at a directory':>22}{'to the browser':>22}  came to")
    for run in runs:
        print(f"{run['name']:24}" + "".join(f"{brief(run[k]):>22}" for k in ("owner", "account", "directory", "browser")) + "  " + " ".join(run["outcomes"]))
    before = runs[0]
    for run in runs[1:]:
        for what in ("owner", "account"):
            worst, usual = sorted(run[what])[int(len(run[what]) * 0.95)], sorted(before[what])[int(len(before[what]) * 0.95)]
            # Half a second more than before is the crowd's share of this computer, and one of forty may come in the moment an
            # outage begins; a service's three seconds are not.
            check(f"{run['name']}: the {what} waits for no service", worst < usual + 500 and max(run[what]) < usual + 1500,
                  f"{worst:.0f} ms, {max(run[what]):.0f} at most, {usual:.0f} before")
        # Everyone who tries a service is told what is so: nobody of theirs is known there, or it does not answer.
        want = {"none-set": [], "answering": ["away", "wrong"]}.get(run["name"], ["down"])
        came = dict(run["outcomes"])
        # A service that answers may be a moment too late for one visitor in twenty where the computer is busy with something else.
        if "down" not in want and came.get("down", 0) <= sum(came.values()) / 20:
            came.pop("down", None)
        check(f"{run['name']}: what the visitors at the services came to", set(came) - {"away"} == set(want) - {"away"}, run["outcomes"])
        # A typed password waits three seconds at most in all; a browser on its way out, ten, while the service's document is
        # fetched the first time.
        longest = max(run["directory"]), max(run["browser"])
        check(f"{run['name']}: nobody waits longer for a service than it is given", longest[0] < 4500 and longest[1] < 11000, f"{longest} ms")


if __name__ == "__main__":
    stage, *rest = sys.argv[1:]
    if stage == "services":
        # The three as the sign-ins left them, all on, as an owner has them.
        with database() as db:
            for p in providers.listed(db):
                providers.turn(db, p.id, rest != ["off"])
    else:
        {"sign-in": sign_in, "speed": speed, "away": away, "back": back, "compare": compare}[stage](*rest)
    sys.exit(1 if failures else 0)
