"""The addresses a browser goes through on its way to a sign-in service and back, /opendmtq/sso/, for all three doors: the admin
pages, the players' site and the PC client. The server passes them here from anywhere (server/entrypoint.sh,
host/opendmtq_host/apache.py), also where the admin pages are kept to the server PC, as players sign in through them too.

    start       leaves for the service, with this browser's mark in a cookie
    callback    the one return address the services know: on to the door the sign-in was begun at
    open        a one-time address: a trial sign-in, an account's link, a sign-in on its way back to the server PC's localhost
    out         signs out at the service too, where it is set so
    check       the site's own question whether an ID and a password are right, signed; no proxy passes it

What a sign-in comes to is signin/handoff.py's; here it becomes a cookie, a redirect or a page. No answer is kept by a cache or
named to another site, and the request logs leave the callback out (its address has the service's one-time code)."""

import base64
import binascii
import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import time
import urllib.parse

from flask import Response, make_response, redirect, render_template, request, url_for
from markupsafe import Markup

from .. import metrics
from ..signin import errors, events, flows, handoff, oidc, providers
from ..signin.errors import SignInError
from . import auth, core, this_pc
from .core import DB_ERRORS, SSO, app, changed, db

try:
    from . import signin_page
except ImportError:
    signin_page = None

# The doors a browser begins at (a trial and a link begin at their one-time address, open).
DOORS = ("admin", "site", "launcher")
# Where each door's own page says what came of a sign-in that did not go through. The PC client has no page here: it listens.
PAGES = {"admin": core.BASE + "/login", "site": "/opendmtq/login.php"}
# Where a person goes on to when no page was named.
HOME = {"admin": core.BASE + "/", "site": "/opendmtq/"}

# A page of the players' site, as its own sign-in takes one (server/portal/auth.php safe_next()).
SITE_PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.?=&%-]*\Z")
# The longest address of a page that is kept for a sign-in.
PAGE_MOST = 1000
# The server PC's own names for itself, whose pages nobody else can be sent to: a sign-in begun there goes back there.
LOOPBACK = re.compile(r"https?://(?:localhost|127(?:\.\d{1,3}){3}|\[::1\])(?::\d{1,5})?\Z")
# A challenge: the base64url of a SHA-256.
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}\Z")

# Which service this browser signed in with, for signing out there too (out); as long as the site's own sign-in lasts.
OUT_COOKIE = "opendmtq_sso_with"
OUT_LIFE = 30 * 86400
# A state that is no sign-in's: back from a service's sign-out (out), with the door and the address it goes back to.
SIGNED_OUT = re.compile(r"signed-out\.(admin|site)(?:\.([A-Za-z0-9_-]{1,120}))?\Z")

# What the internal check takes: a form's two fields are a few hundred bytes.
CHECK_MOST = 8192
# How old a signed question may be, in seconds (the two parts' clocks on two computers).
SIGNED_SECONDS = 60


class CallbackUnlogged(logging.Filter):
    """gunicorn's own request log without the query of the addresses here: the service's one-time code and the state are in
    the callback's."""

    def filter(self, record):
        """The request line of such a request cut at its question mark; every line stays."""
        atoms = record.args
        if isinstance(atoms, dict) and str(atoms.get("U", "")).startswith(SSO + "/"):
            line = str(atoms.get("r", "")).split(" ")
            atoms["r"], atoms["q"] = " ".join([line[0], str(atoms["U"]), line[-1]]), ""
        return True


logging.getLogger("gunicorn.access").addFilter(CallbackUnlogged())


@app.after_request
def never_kept(response):
    """Every answer here is for this browser in this moment."""
    if request.path.startswith(SSO + "/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


# ------------------------------------------------------------------------------------------------ where the visit is

def visited():
    """The address this visit came to, as the browser has it: scheme://host[:port]. Through the server's Apache the name is in
    X-Forwarded-Host, and which of its doors took the visit in X-Forwarded-Proto; on this service's own port neither is there.
    It decides where this same browser is sent and nothing else."""
    name = (request.headers.get("X-Forwarded-Host") or request.host).split(",")[0].strip()
    https = request.is_secure or request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https"
    return ("https" if https else "http") + "://" + name


def same_server(a, b):
    """Whether a browser keeps the same cookies for two addresses, and sends them as safely: the same scheme and name,
    whatever the port."""
    a, b = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    return (a.scheme, (a.hostname or "").lower()) == (b.scheme, (b.hostname or "").lower())


def page_of(door, page):
    """page where it is one this door may go on to, else the door's first one: a path of this server, never an address."""
    page = str(page or "")
    fits = len(page) <= PAGE_MOST and (page.startswith(core.BASE + "/") if door == "admin" else bool(SITE_PAGE.match(page)))
    return page if fits else HOME.get(door, "/opendmtq/")


def mark_kept(response, mark):
    """The browser's mark in its cookie: to these addresses alone, never to a script or another site's request."""
    response.set_cookie(flows.COOKIE, mark, max_age=flows.LIFE, path=SSO, secure=visited().startswith("https:"), httponly=True,
                        samesite="Lax")
    return response


def mark_here():
    """The mark this browser has, "" for none."""
    mark = request.cookies.get(flows.COOKIE, "")
    return mark if flows.MARK.match(mark) else ""


# ------------------------------------------------------------------------------------------------ what a browser is shown

def landing(state, status=200, **values):
    """The page a browser stands on between a service and this server (signin_page.landing() says which states there are)."""
    if signin_page is None:
        return bare(state, status, **values)
    return make_response(render_template("signin_land.html", land=signin_page.landing(state, **values)), status)


def bare(state, status, to="", form=None, why="", result=None, account="", **_):
    """The same without the Sign-in page's module: the state's name, and its form or its way on."""
    form = {"key": ""} if state == "open" else form
    fields = Markup("").join(Markup('<input type="hidden" name="{}" value="{}">').format(k, v) for k, v in (form or {}).items())
    script = Markup("<script>(function(f){if(f.key&&!f.key.value)f.key.value=location.hash.slice(1);if(f.key?f.key.value&&!f.go:1)f.submit()})"
                    "(document.forms[0])</script>")
    body = (Markup('<form method="post" action="{}">{}<button>OK</button></form>').format(to, fields) + script if form is not None
            else Markup('<a href="{}">OK</a>').format(to) if to else Markup(""))
    return make_response(Markup('<!doctype html><title>OpenDMTQ</title><p id="{}">{}</p>').format(
        state, why or (result or {}).get("why") or account or state) + body, status)


def named(provider_id):
    """A service's name and its mark for the page; its name "" for one that is not there."""
    try:
        with db() as con:
            provider = providers.one(con, provider_id) if provider_id else None
    except DB_ERRORS:
        provider = None
    if provider is None or signin_page is None:
        return {"name": provider.name if provider else "", "mark": None}
    return {"name": provider.name, "mark": (signin_page.BY_KEY.get(provider.preset) or signin_page.BY_KEY[provider.kind])["mark"]}


def told(outcome, why):
    """The one word a door's page is given for a sign-in that did not go through: the reason where it is the person's own to
    know, else the outcome. The page looks its words up by it; no text goes through an address."""
    return why if why in errors.PERSONS else outcome


def stopped(door, outcome, why, provider_id, carry, origin=""):
    """The way on from a sign-in that did not go through: the door's own page with the word for it, or the PC client's
    listener. origin: another address of this server's that the page is on (the server PC's localhost)."""
    word = told(outcome, why)
    if door == "launcher" and carry.get("port"):
        return redirect(f"http://127.0.0.1:{int(carry['port'])}/done?" + urllib.parse.urlencode({"error": word, "provider": provider_id}))
    if door in PAGES:
        return redirect(origin + PAGES[door] + "?" + urllib.parse.urlencode(
            {"sso": word, "provider": provider_id, "next": page_of(door, carry.get("next"))}))
    return landing("refused", 400, outcome=outcome, why=why, **named(provider_id))


def answers_always(view):
    """A view whose database does not answer says that the sign-in did not go through, in the look of these pages: the admin
    pages' own error page is not for a player."""
    @functools.wraps(view)
    def shown(*args, **kw):
        """The view, or that page."""
        try:
            return view(*args, **kw)
        except DB_ERRORS:
            app.logger.warning("the database did not answer at %s", request.path)
            return landing("refused", 503, outcome="down", why="database", name=core.server_name() or "OpenDMTQ", mark=None)
    return shown


# ------------------------------------------------------------------------------------------------ leaving

@app.route(SSO + "/start")
@answers_always
def sso_start():
    """A browser leaves for a service: ?provider=, door= and next= (the admin pages, the site) or port= and challenge= (the PC
    client, which listens there and keeps the challenge's verifier)."""
    door, provider_id = request.args.get("door", ""), request.args.get("provider", "")[:64]
    if door not in DOORS:
        return landing("refused", 400, outcome="refused", why="bad_request", **named(provider_id))
    if door == "launcher":
        port, challenge = request.args.get("port", ""), request.args.get("challenge", "")
        if not (re.fullmatch(r"\d{4,5}", port) and 1024 <= int(port) <= 65535 and CHALLENGE.match(challenge)):
            return landing("refused", 400, outcome="refused", why="bad_request", **named(provider_id))
        carry = {"port": int(port), "challenge": challenge}
    else:
        carry = {"next": page_of(door, request.args.get("next"))}
    here, home = visited(), this_pc.site_url()
    if not same_server(here, home) and not request.args.get("moved"):
        # The service sends the browser back to the server's own address, where the cookie must be: the sign-in begins there.
        # Once (moved): behind a proxy that hides the address the visitor came to, it goes on from wherever it is.
        query = {k: v for k, v in request.args.items() if k in ("provider", "door", "next", "port", "challenge")}
        answer = redirect("")
        if door == "admin" and LOOPBACK.match(here):
            # Begun on the server PC's localhost, where alone the admin pages may open: it goes back there (callback), to this
            # browser alone, which has the mark that the challenge is of.
            mark = mark_here() or flows.new_mark()
            mark_kept(answer, mark)
            query.update({"from": here, "fit": flows.challenge_of(mark)})
        answer.location = home + SSO + "/start?" + urllib.parse.urlencode({**query, "moved": "1"})
        return answer
    if door == "admin" and LOOPBACK.match(request.args.get("from", "")) and CHALLENGE.match(request.args.get("fit", "")):
        carry.update({"from": request.args["from"], "fit": request.args["fit"]})
    if door == "admin" and not core.PASSWORD:
        # These pages are off (no owner's password is set): their sign-in page says so.
        return redirect(url_for("login"))
    return leave(provider_id, door, carry)


def leave(provider_id, door, carry):
    """The browser sent to a service, its mark in its cookie; or the way on from one that could not begin."""
    try:
        with db() as con:
            to, mark = handoff.start(con, provider_id, door, this_pc.site_url(), carry, mark_here(), auth.client_ip())
    except SignInError as e:
        if door in DOORS:
            metrics.signin(door, e.outcome)
        if door == "test":
            with db() as con:
                return landing("tried", result=handoff.trial_stopped(con, carry, e), **named(provider_id))
        return stopped(door, e.outcome, e.why, provider_id, carry, carry.get("from", ""))
    return mark_kept(redirect(to), mark)


# ------------------------------------------------------------------------------------------------ back

@app.route(SSO + "/callback")
@answers_always
def sso_callback():
    """The return address every service knows: what came of the sign-in, at the door it was begun at."""
    state = request.args.get("state", "")
    gone = SIGNED_OUT.match(state)
    if gone:
        return signed_out(gone.group(1), gone.group(2))
    with db() as con:
        came = handoff.back(con, request.args, mark_here(), core.ADMIN_USER, auth.client_ip())
    if not came.door:
        # No sign-in of this browser's: over, or begun elsewhere. The page it was begun at says so, beside its form.
        door = flows.door_of(state)
        if door in DOORS:
            metrics.signin(door, came.outcome)
        return stopped(door if door in PAGES else "", came.outcome, came.why, "", {})
    if came.door == "test":
        return landing("tried", result=came.tried, **named(came.provider))
    if came.door == "link":
        if came.ok:
            return landing("linked", account=came.account, **named(came.provider))
        return landing("refused", 403, outcome=came.outcome, why=came.why, **named(came.provider))
    if not came.ok:
        metrics.signin(came.door, came.outcome)
        if came.door == "admin":
            changed("login:failed", ", ".join(x for x in (came.who, auth.client_ip(), came.name) if x))
        return stopped(came.door, came.outcome, came.why, came.provider, came.carry, came.carry.get("from", ""))
    return {"admin": admin_in, "site": site_in, "launcher": launcher_in}[came.door](came)


def signs_out_there(response, provider_id):
    """The service this browser came in with, remembered for its signing out where that is set to sign out there too."""
    with db() as con:
        provider = providers.one(con, provider_id)
    if provider is not None and provider.settings.get("sign_out_there"):
        response.set_cookie(OUT_COOKIE, provider.id, max_age=OUT_LIFE, path=SSO, secure=visited().startswith("https:"),
                            httponly=True, samesite="Lax")
    else:
        # Signed in before with another one: that is not what this sign-in ends at.
        response.delete_cookie(OUT_COOKIE, path=SSO)
    return response


def admin_in(came):
    """Signed in to the admin pages, or on the way to them at the server PC's localhost."""
    if came.carry.get("from") and came.carry.get("fit"):
        with db() as con:
            key = handoff.admin_key(con, came.account, (came.provider, came.name), page_of("admin", came.carry.get("next")),
                                    came.carry["fit"])
        # Behind the #: the key is in no log and no other address of that browser's.
        return redirect(f"{came.carry['from']}{SSO}/open#{key}")
    return admin_session(came.account, came.name, came.carry.get("next"), came.provider)


def admin_session(name, service, page, provider_id):
    """This browser's session as the account, as after a password on the sign-in page."""
    who = auth.admin_account(name)
    if who is None:
        # Switched off, or its admin rights taken, in this moment.
        return stopped("admin", "not_allowed", "not_admin", provider_id, {"next": page})
    auth.sign_in_as(*who)
    changed("login:ok", f"{who[0]}, {auth.client_ip()}, {service}")
    metrics.signin("admin", "ok")
    return signs_out_there(redirect(page_of("admin", page)), provider_id)


def site_in(came):
    """On to the players' site, whose own sign-in makes its cookie: a page of this server that posts a one-time sign-in there.
    Posted and not in an address; from here and not from the service, as the site takes nothing another site sends."""
    page = page_of("site", came.carry.get("next"))
    with db() as con:
        once = handoff.site_link(con, came.account, page)
    return signs_out_there(landing("hand", to=PAGES["site"], form={"once": once, "next": page}, **named(came.provider)), came.provider)


def launcher_in(came):
    """On to the PC client, which listens on the visitor's own computer: a code that only its verifier turns into a sign-in."""
    with db() as con:
        code = handoff.launcher_code(con, came.account, came.provider, came.carry["challenge"])
    return redirect(f"http://127.0.0.1:{int(came.carry['port'])}/done?" + urllib.parse.urlencode({"code": code}))


# ------------------------------------------------------------------------------------------------ one-time addresses

@app.route(SSO + "/open", methods=["GET", "POST"])
@answers_always
def sso_open():
    """A one-time address. Its key is behind the #, which no server sees: the page posts it. An account's link says first whose
    account it links to what, and goes on with a button: whatever reads a message's links before its reader does not use
    it up."""
    if request.method != "POST":
        return landing("open", to=SSO + "/open")
    if (request.content_length or 0) > CHECK_MOST:
        return landing("gone", 400)
    key = request.form.get("key", "")[:200]
    with db() as con:
        back = handoff.admin_opened(con, key, mark_here())
        once = None if back else handoff.opened(con, key, look=True)
        if once and (once["do"] != "link" or request.form.get("go")):
            once = handoff.opened(con, key)
    if back:
        return admin_session(back["account"], back["name"], back["next"], back["provider"])
    if not once:
        return landing("gone", 400)
    if once["do"] == "link" and not request.form.get("go"):
        return landing("link", account=once["account"], to=SSO + "/open", form={"key": key, "go": "1"}, **named(once["provider"]))
    return leave(once["provider"], "test" if once["do"] == "trial" else "link", once)


# ------------------------------------------------------------------------------------------------ signing out there too

@app.route(SSO + "/out")
@answers_always
def sso_out():
    """After signing out here (?door=admin or site): to the sign-out of the service this browser came in with, where that is
    set, and back to the door's page from there; straight to that page without one, or while the service does not answer."""
    door = request.args.get("door", "")
    door = door if door in PAGES else "site"
    to = PAGES[door]
    with db() as con:
        provider = providers.one(con, request.cookies.get(OUT_COOKIE, "")[:64])
        if provider is not None and provider.on:
            here = visited()
            # The admin pages on the server PC's localhost: back to there.
            origin = "." + base64.urlsafe_b64encode(here.encode("ascii", "replace")).rstrip(b"=").decode("ascii") if LOOPBACK.match(here) else ""
            try:
                to = oidc.sign_out_url(con, provider, handoff.return_url(this_pc.site_url()), f"signed-out.{door}{origin}") or to
            except SignInError as e:
                if not getattr(e, "again", False):
                    events.note(con, provider.id, door, e.outcome, e.why, address=auth.client_ip())
    answer = redirect(to)
    answer.delete_cookie(OUT_COOKIE, path=SSO)
    return answer


def signed_out(door, origin):
    """Back from a service's own sign-out: the door's page, at the address it was left from."""
    try:
        origin = base64.urlsafe_b64decode((origin or "") + "=" * (-len(origin or "") % 4)).decode("ascii")
    except (binascii.Error, ValueError):
        origin = ""
    return redirect((origin if LOOPBACK.match(origin) else "") + PAGES[door])


# ------------------------------------------------------------------------------------------------ the site's own question

def signed(header, key, body, now=None):
    """Whether header (X-OpenDMTQ-Internal: <time>:<hex HMAC-SHA256 of "sso-check:<time>:<hex SHA-256 of the body>" by the
    server's internal key>) was made by a part of this server for this body within SIGNED_SECONDS."""
    m = re.fullmatch(r"([0-9]{1,12}):([0-9a-f]{64})", (header or "").strip())
    if not key or not m or abs((time.time() if now is None else now) - int(m.group(1))) > SIGNED_SECONDS:
        return False
    says = f"sso-check:{int(m.group(1))}:{hashlib.sha256(body).hexdigest()}"
    return hmac.compare_digest(hmac.new(key.encode("utf-8"), says.encode("ascii"), hashlib.sha256).hexdigest(), m.group(2))


def said(status, value):
    """A JSON answer."""
    return Response(json.dumps(value, ensure_ascii=False, separators=(",", ":")), status, mimetype="application/json")


@app.route(SSO + "/check", methods=["POST"])
def sso_check():
    """An ID and a password that no account here has, asked of the directories for the site's pages (its sign-in page and the
    PC client's): handoff.Arrived.public(). Only with the server's own signature, whoever reaches this address."""
    body = request.get_data(cache=False) if (request.content_length or 0) <= CHECK_MOST else b""
    with db() as con:
        key = metrics.internal_key(lambda: con)
    if not body or not signed(request.headers.get("X-OpenDMTQ-Internal"), key, body):
        return said(403, {"error": "signature"})
    try:
        asked = json.loads(body)
        login, password, door, address = (asked[k] for k in ("login", "password", "door", "address"))
    except (ValueError, KeyError, TypeError):
        return said(400, {"error": "bad_request"})
    if not all(isinstance(v, str) for v in (login, password, door, address)) or door not in DOORS:
        return said(400, {"error": "bad_request"})
    try:
        address = str(ipaddress.ip_address(address))
    except ValueError:
        # For the record alone: a visitor whose address the site does not know.
        address = ""
    try:
        with db() as con:
            return said(200, handoff.check_password(con, login, password, door, core.ADMIN_USER, address).public())
    except DB_ERRORS:
        return said(200, handoff.Arrived("down", "database").public())
