"""The addresses a browser goes through on its way to a sign-in service and back, /opendmtq/sso/, for all three doors: the admin
pages, the players' site and the PC client. The server passes them here from anywhere (server/entrypoint.sh,
host/opendmtq_host/apache.py), also where the admin pages are kept to the server PC, as players sign in through them too.

    start       leaves for the service, with this browser's mark in a cookie
    callback    the one return address the services know: on to the door the sign-in was begun at
    open        a one-time address: a trial sign-in, an account's link, a sign-in on its way back to the server PC's localhost
    out         signs out at the service too, where it is set so
    check       the site's own question whether an ID and a password are right, signed; no proxy passes it
    known       the site's own question whether a directory knows a new ID as somebody else's, the same way

What a sign-in comes to is signin/handoff.py's; here it becomes a cookie, a redirect or a page. No answer is kept by a cache or
named to another site, and the request logs leave the callback out (its address has the service's one-time code)."""

import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import threading
import time
import urllib.parse

from flask import Response, make_response, redirect, render_template, request, url_for

from .. import metrics, strings
from ..signin import errors, events, flows, handoff, oidc, providers
from ..signin.errors import SignInError
from . import auth, core, setup, signin_page, this_pc
from .core import DB_ERRORS, SSO, app, changed, db

# The doors a browser begins at (a trial and a link begin at their one-time address, open).
DOORS = ("admin", "site", "launcher")
# Each door's sign-in page. The PC client has none here: it listens.
PAGES = {"admin": core.BASE + "/login", "site": "/opendmtq/login.php"}
# Where a person goes on to when no page was named.
HOME = {"admin": core.BASE + "/", "site": "/opendmtq/"}

# A page of the players' site, as its own sign-in takes one (server/portal/auth.php safe_next()).
SITE_PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.?=&%-]*\Z")
# How long a one-time address' page may stand before its button is pressed.
OPEN_LIFE = 86400
# The server PC's own names for itself, whose pages nobody else can be sent to: a sign-in begun there goes back there.
LOOPBACK = re.compile(r"https?://(?:localhost|127(?:\.\d{1,3}){3}|\[::1\])(?::\d{1,5})?\Z")
# A challenge: the base64url of a SHA-256.
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}\Z")

# Which service this browser signed in with, for signing out there too (out); as long as the site's own sign-in lasts.
OUT_COOKIE = "opendmtq_sso_with"
OUT_LIFE = 30 * 86400
# A state that is no sign-in's: back from a service's sign-out (out), with the door and the token of the address it goes back
# to (handoff.keep_from).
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
        # No page is told an address of here, which may have a one-time code in it: the server's name alone. With "no-referrer" a
        # browser hides even from this server that a form is of its own page, and an older one has nothing else to say it with.
        response.headers["Referrer-Policy"] = "strict-origin"
    return response


def load_libraries():
    """The libraries of the services that are on, loaded while nobody waits: on a slow PC that takes seconds, which the first
    person to sign in would wait for. In a thread of its own, as a request may run the start's work."""
    try:
        with db() as con:
            kinds = {p.kind for p in providers.listed(con) if p.on}
    except DB_ERRORS:
        return False
    threading.Thread(target=lambda: [providers.library(kind) for kind in kinds], name="signin-libraries", daemon=True).start()
    return True


core.at_start(load_libraries)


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


def on_this_pc(here):
    """Whether a visit to here is one to the server PC's own localhost, made on it, and here is an address of this server's: its
    own port, or the one this service listens on itself. The name alone says nothing: whoever asks writes it, and another
    program of that computer may listen at another port, which would be given the key to the admin pages. In Kubernetes the
    computer is whoever's port-forward it is, at the port they chose for it."""
    if not LOOPBACK.match(here) or not this_pc.from_this_pc():
        return False
    at, through = urllib.parse.urlsplit(here), request.headers.get("X-Forwarded-Host")
    if setup.IN_KUBERNETES and not through:
        return True
    ports = {core.own_port()} if through else {core.own_port(), int(request.environ.get("SERVER_PORT") or 0)}
    return (at.port or (443 if at.scheme == "https" else 80)) in ports


def from_another_site():
    """Whether the browser says that another site's page sent this: as the players' site asks of every sign-in there
    (server/portal/auth.php from_another_site()). A form there would go on in the visitor's name with a key of its own."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site not in ("same-origin", "none")
    origin = request.headers.get("Origin")
    if origin is None:
        return False
    # A browser too old to say it names the page a form came from; the ports aside, as a proxy in front may leave them out.
    return (urllib.parse.urlsplit(origin).hostname or "") != (urllib.parse.urlsplit(visited()).hostname or "").lower()


def is_picture():
    """Whether the browser says that a page asked for this as a part of itself (a picture, a script, a frame): nobody is leaving
    for anywhere. A browser too old to say anything is taken for a visitor."""
    return request.headers.get("Sec-Fetch-Dest", "document") != "document"


def page_of(door, page):
    """page where it is one this door may go on to, else the door's first one: a path of this server, never an address."""
    page = str(page or "")
    fits = core.fits(page) and (page.startswith(core.BASE + "/") if door == "admin" else bool(SITE_PAGE.match(page)))
    return page if fits else HOME.get(door, "/opendmtq/")


def mark_kept(response, mark, life=flows.LIFE):
    """The browser's mark in its cookie: to these addresses alone, never to a script or another site's request."""
    response.set_cookie(flows.COOKIE, mark, max_age=life, path=SSO, secure=visited().startswith("https:"), httponly=True,
                        samesite="Lax")
    return response


def mark_here():
    """The mark this browser has, "" for none."""
    mark = request.cookies.get(flows.COOKIE, "")
    return mark if flows.MARK.match(mark) else ""


# ------------------------------------------------------------------------------------------------ what a browser is shown

def landing(state, status=200, **values):
    """The page a browser stands on between a service and this server (signin_page.landing() says which states there are)."""
    return make_response(render_template("signin_land.html", lands=signin_page.lands(state, **values)), status)


def named(provider_id):
    """A service's name and its mark for the page; for one that is not there (any more) this server's name and no mark."""
    try:
        with db() as con:
            provider = providers.one(con, provider_id) if provider_id else None
    except DB_ERRORS:
        provider = None
    if provider is None:
        return {"name": core.server_name() or "OpenDMTQ", "mark": None}
    return {"name": provider.name, "mark": (signin_page.BY_KEY.get(provider.preset) or signin_page.BY_KEY[provider.kind])["mark"]}


def site_start(provider_id):
    """Where a sign-in to the site begins at a service; "" where it does not serve the site."""
    with db() as con:
        provider = providers.one(con, provider_id)
    serves = provider is not None and provider.on and "site" in provider.doors
    return SSO + "/start?" + urllib.parse.urlencode({"provider": provider_id, "door": "site"}) if serves else ""


def going_on(token, **more):
    """The fields that a page's button goes on with from here (sso_open): the page's token, and what this browser alone can know."""
    return {"going": token, "fit": flows.challenge_of(mark_here()), **more}


def mark_stays(answer):
    """A page that asks before it goes on: the browser's mark, which its button needs, is there as long as the page may stand."""
    return mark_kept(answer, mark_here(), OPEN_LIFE) if mark_here() else answer


def not_linked(outcome, why, provider_id, token, who="", account=""):
    """An account's link that did not come about: why, and the way on. Its address is as good as before: the service is asked for
    another account where one could do, else for the same again."""
    if why == "ran_out" and token:
        # Another sign-in used the address meanwhile.
        return landing("gone", 400)
    goes_on = bool(token) and why not in ("provider_gone", "no_account", "owners_id")
    return mark_stays(landing("refused", {"down": 503, "refused": 400}.get(outcome, 403), outcome=outcome, why=why, who=who, account=account, linking=True,
                              to=SSO + "/open" if goes_on else "", form=going_on(token, other="1") if goes_on else None, **named(provider_id)))


def person_why(why):
    """A reason as the PC client knows it: a service that was removed is off to it."""
    return "provider_off" if why == "provider_gone" else why


def to_client(carry, **said):
    """On to the PC client's listener on the visitor's own computer, with the challenge it began with as the mark of its own
    sign-in: what any other program there sends to its port has none."""
    return redirect(f"http://127.0.0.1:{int(carry['port'])}/done?" + urllib.parse.urlencode({**said, "state": carry["challenge"]}))


def stopped(door, outcome, why, provider_id, carry, who="", account=""):
    """The way on from a sign-in that did not go through: the PC client's listener, with one word for it (the reason where it
    is the person's own to know, else the outcome); the admin pages' sign-in page, where it was begun at the server PC's
    localhost the one there, which says it above its form; for everyone else a page that says it, and the way back."""
    if door == "launcher" and carry.get("port"):
        why = person_why(why)
        # Whose sign-in it was: on their own computer alone, for the PC client's words.
        return to_client(carry, error=why if why in errors.PERSONS else outcome, provider=provider_id, **({"who": who[:100]} if who else {}))
    back = "?" + urllib.parse.urlencode({"next": page_of(door, carry.get("next"))}) if door in PAGES else ""
    if door == "admin":
        with db() as con:
            token = handoff.keep_told(con, outcome, why, named(provider_id)["name"], who, account)
        return redirect(f"{carry.get('from', '')}{PAGES[door]}{back}&" + urllib.parse.urlencode({"sso": token}))
    # A service that does not answer is the server's trouble; everything else is this sign-in's.
    status = {"down": 503, "refused": 400}.get(outcome, 403)
    # Who the service let in may have another account there, and it would let the same one in again without a question.
    other = SSO + "/start?" + urllib.parse.urlencode({"provider": provider_id, "door": door, "next": page_of(door, carry.get("next")), "other": "1"})
    return landing("refused", status, outcome=outcome, why=why, who=who, account=account, to=PAGES["site"] + back if door == "site" else "",
                   other=other if door == "site" and why in signin_page.ANOTHER else "", **named(provider_id))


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
    client, which listens there and keeps the challenge's verifier). other=1: for someone whom the service would sign in with an
    account that may not come in here, so that it asks who they are."""
    door, provider_id = request.args.get("door", ""), request.args.get("provider", "")[:64]
    if is_picture():
        # Before anything is counted: another site's page with a few hundred pictures would keep a whole office out.
        return "", 403
    if door not in DOORS:
        return stopped("", "refused", "bad_request", provider_id, {})
    if door == "launcher":
        port, challenge = request.args.get("port", ""), request.args.get("challenge", "")
        if not (re.fullmatch(r"\d{4,5}", port) and 1024 <= int(port) <= 65535 and CHALLENGE.match(challenge)):
            return stopped("", "refused", "bad_request", provider_id, {})
        carry = {"port": int(port), "challenge": challenge}
    else:
        carry = {"next": page_of(door, request.args.get("next"))}
    here, home = visited(), this_pc.site_url()
    if not same_server(here, home) and not request.args.get("moved"):
        # The service sends the browser back to the server's own address, where the cookie must be: the sign-in begins there.
        # Once (moved): behind a proxy that hides the address the visitor came to, it goes on from wherever it is.
        query = {k: v for k, v in request.args.items() if k in ("provider", "door", "next", "port", "challenge", "other")}
        answer = redirect("")
        if door == "admin" and on_this_pc(here):
            # Begun on the server PC's localhost, where alone the admin pages may open: it goes back there (callback), to this
            # browser alone, whose mark there is kept with the address. The way there has no more than a token for both.
            mark = mark_here() or flows.new_mark()
            mark_kept(answer, mark)
            with db() as con:
                query["from"] = handoff.keep_from(con, here, mark)
        answer.location = home + SSO + "/start?" + urllib.parse.urlencode({**query, "moved": "1"})
        return answer
    if door == "admin" and request.args.get("from"):
        with db() as con:
            carry.update(handoff.came_from(con, request.args["from"]) or {})
    if door == "admin" and not core.PASSWORD:
        # These pages are off (no owner's password is set): their sign-in page says so.
        return redirect(url_for("login"))
    return leave(provider_id, door, carry, request.args.get("other") == "1")


def leave(provider_id, door, carry, other=False):
    """The browser sent to a service, its mark in its cookie; or the way on from one that could not begin."""
    try:
        with db() as con:
            to, mark = handoff.start(con, provider_id, door, this_pc.site_url(), carry, mark_here(), auth.client_ip(), other)
    except SignInError as e:
        if door in DOORS:
            metrics.signin(door, e.outcome)
        if door == "test":
            with db() as con:
                return landing("tried", result=handoff.trial_stopped(con, carry, e), **named(provider_id))
        if door == "link":
            with db() as con:
                return not_linked(e.outcome, e.why, provider_id, handoff.keep_going(con, carry, mark_here()))
        return stopped(door, e.outcome, e.why, provider_id, carry)
    return mark_kept(redirect(to), mark)


# ------------------------------------------------------------------------------------------------ back

@app.route(SSO + "/callback/<key>")
@answers_always
def sso_callback(key):
    """A service's own return address: what came of the sign-in, at the door it was begun at."""
    state = request.args.get("state", "")
    gone = SIGNED_OUT.match(state)
    if gone:
        return signed_out(gone.group(1), gone.group(2))
    with db() as con:
        came = handoff.back(con, request.args, mark_here(), core.ADMIN_USER, auth.client_ip(), key)
    if not came.door:
        # No sign-in of this browser's: over, or begun elsewhere. It is told so, with the way back to where it was begun.
        door = flows.door_of(state)
        if door in DOORS:
            metrics.signin(door, came.outcome)
        if door == "link":
            return not_linked(came.outcome, came.why, "", "")
        return stopped(door if door in PAGES else "", came.outcome, came.why, "", {})
    if came.door == "test":
        # Who was signed in there without a question can be somebody else the next time.
        return mark_stays(landing("tried", result=came.tried, other=SSO + "/open" if came.going and came.who else "",
                                  asks=going_on(came.going, other="1"), **named(came.provider)))
    if came.door == "link":
        if not came.ok:
            return not_linked(came.outcome, came.why, came.provider, came.going, came.who, came.values.get("account") or came.account)
        return mark_stays(landing("ask", who=came.who, account=came.account, to=SSO + "/open", form=going_on(came.going), other=SSO + "/open",
                                  asks=going_on(came.going, other="1"), **named(came.provider)))
    if not came.ok:
        metrics.signin(came.door, came.outcome)
        if came.door == "admin":
            changed("login:failed", auth.noted(came.who, auth.client_ip(), came.name))
        return stopped(came.door, came.outcome, came.why, came.provider, came.carry, came.who, came.values.get("account") or came.account)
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
    who = auth.admin_account(name, provider_id)
    if who is None:
        # Switched off, or its admin rights taken, in this moment.
        return stopped("admin", "not_allowed", "not_admin", provider_id, {"next": page}, name)
    auth.sign_in_as(*who, by=provider_id)
    changed("login:ok", auth.noted(who[0], auth.client_ip(), service))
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
    return to_client(came.carry, code=code)


# ------------------------------------------------------------------------------------------------ one-time addresses

@app.route(SSO + "/open", methods=["GET", "POST"])
@answers_always
def sso_open():
    """A one-time address. Its key is behind the #, which no server sees: the page posts it, with what only this browser's own
    page here can know (the challenge of its mark). An account's link says first whose account it links to what, and goes on
    with a button: whatever reads a message's links before its reader does nothing, and no other site's page presses it. The
    service is asked who signs in, as the browser may be somebody else's, and back from there the page names whom it would link
    (going): the link is used up by that button alone, and whoever was the wrong one, was kept waiting by the service or cancelled
    there goes on from the page they are on, or opens the link again."""
    if request.method != "POST":
        mark, lang = mark_here() or flows.new_mark(), request.args.get("lang")
        # In its maker's language, and the pages after it, for a browser that has chosen none here.
        theirs = lang in strings.STRINGS and core.LANG_COOKIE not in request.cookies
        if theirs:
            request.page_lang = lang
        answer = mark_kept(landing("open", to=SSO + "/open", form={"fit": flows.challenge_of(mark)}), mark, OPEN_LIFE)
        return core.lang_kept(answer, lang) if theirs else answer
    fit = flows.challenge_of(mark_here())
    if (request.content_length or 0) > CHECK_MOST or from_another_site() or not mark_here() \
            or not hmac.compare_digest(request.form.get("fit", "").encode("utf-8", "replace"), fit.encode("ascii")):
        return landing("gone", 400)
    if request.form.get("going"):
        return sso_goes_on(request.form["going"][:200])
    key = request.form.get("key", "")[:200]
    with db() as con:
        back = handoff.admin_opened(con, key, mark_here())
        once = None if back else handoff.opened(con, key, look=True)
        if once and once["do"] != "link":
            once = handoff.opened(con, key)
    if back:
        return admin_session(back["account"], back["name"], back["next"], back["provider"])
    if not once:
        return landing("gone", 400)
    if once["do"] == "link" and not request.form.get("go"):
        return landing("link", account=once["account"], to=SSO + "/open", form={"key": key, "go": "1", "fit": fit}, **named(once["provider"]))
    return leave(once["provider"], "test" if once["do"] == "trial" else "link", once, other=once["do"] == "link")


def sso_goes_on(token):
    """A button of the page that a one-time address' browser came back to (sso_open has looked at whose form it is): the service
    asked for another account (other), or the person whom the page names linked."""
    with db() as con:
        kept = handoff.going(con, token, mark_here())
        if kept and not request.form.get("other") and kept["do"] == "link" and kept["subject"]:
            came = handoff.link_them(con, kept, core.ADMIN_USER, auth.client_ip())
            if came.ok:
                return landing("linked", who=came.who, account=came.account, to=site_start(came.provider), **named(came.provider))
            return not_linked(came.outcome, came.why, came.provider, token, came.who, came.values.get("account") or came.account)
    if not kept:
        # The page stood for longer than an hour.
        return not_linked("refused", "ran_out", "", "")
    return leave(kept["provider"], "test" if kept["do"] == "trial" else "link", {k: v for k, v in kept.items() if k not in ("fit", "subject", "who")}, True)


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
            # The admin pages on the server PC's localhost: back to there.
            origin = "." + handoff.keep_from(con, visited()) if on_this_pc(visited()) else ""
            try:
                to = oidc.sign_out_url(con, provider, handoff.return_url(this_pc.site_url(), provider.key), f"signed-out.{door}{origin}") or to
            except SignInError as e:
                if not getattr(e, "again", False):
                    events.note(con, provider.id, door, e.outcome, e.why, address=auth.client_ip(), values=e.values)
    answer = redirect(to)
    answer.delete_cookie(OUT_COOKIE, path=SSO)
    return answer


def signed_out(door, token):
    """Back from a service's own sign-out: the door's page, at the address it was left from."""
    with db() as con:
        left = handoff.came_from(con, token) if token else None
    return redirect((left["from"] if left else "") + PAGES[door])


# ------------------------------------------------------------------------------------------------ the site's own question

def signed(header, key, body, now=None, what="sso-check"):
    """Whether header (X-OpenDMTQ-Internal: <time>:<hex HMAC-SHA256 of "<what>:<time>:<hex SHA-256 of the body>" by the
    server's internal key>) was made by a part of this server for this body within SIGNED_SECONDS. what: which question it is,
    so that the signature of one asks no other."""
    m = re.fullmatch(r"([0-9]{1,12}):([0-9a-f]{64})", (header or "").strip())
    if not key or not m or abs((time.time() if now is None else now) - int(m.group(1))) > SIGNED_SECONDS:
        return False
    says = f"{what}:{int(m.group(1))}:{hashlib.sha256(body).hexdigest()}"
    return hmac.compare_digest(hmac.new(key.encode("utf-8"), says.encode("ascii"), hashlib.sha256).hexdigest(), m.group(2))


def said(status, value):
    """A JSON answer."""
    return Response(json.dumps(value, ensure_ascii=False, separators=(",", ":")), status, mimetype="application/json")


def asked_by_the_site(what, *names):
    """The texts of names in the JSON a part of this server posted, signed for what; or the answer to a question that is none:
    (the texts, None) or (None, the answer)."""
    body = request.get_data(cache=False) if (request.content_length or 0) <= CHECK_MOST else b""
    with db() as con:
        key = metrics.internal_key(lambda: con)
    if not body or not signed(request.headers.get("X-OpenDMTQ-Internal"), key, body, what=what):
        return None, said(403, {"error": "signature"})
    try:
        asked = json.loads(body)
        values = [asked[name] for name in names]
    except (ValueError, KeyError, TypeError):
        values = [None]
    return (values, None) if all(isinstance(v, str) for v in values) else (None, said(400, {"error": "bad_request"}))


@app.route(SSO + "/check", methods=["POST"])
def sso_check():
    """An ID and a password that no account here has, asked of the directories for the site's pages (its sign-in page and the
    PC client's): handoff.Arrived.public(). Only with the server's own signature, whoever reaches this address."""
    values, no = asked_by_the_site("sso-check", "login", "password", "door", "address")
    if no:
        return no
    login, password, door, address = values
    if door not in DOORS:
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


@app.route(SSO + "/known", methods=["POST"])
def sso_known():
    """Whether a directory knows the ID a player wants for their account as somebody else's ({"login": the new ID, "account": the
    one it has now}): {"known"}. Only with the server's own signature."""
    values, no = asked_by_the_site("sso-known", "login", "account")
    if no:
        return no
    with db() as con:
        return said(200, {"known": handoff.known_elsewhere(con, *values, owner=core.ADMIN_USER)})
