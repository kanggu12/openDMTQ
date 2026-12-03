"""A sign-in through a provider put together, between the doors and the providers: what the /opendmtq/sso/ routes (admin/sso.py)
and the admin pages' own form call. Nothing here knows Flask or answers a browser: each function takes what came and says what
it came to, and notes it in the record (events.py).

    start()             a browser leaves for a provider
    back()              it is back: who it is here, or why not
    check_password()    an ID and a password no account here has, asked of the directories
    known_elsewhere()   whether a directory knows an ID that an account is to get as somebody else's
    launcher_code()     the one-time code the PC launcher exchanges for its sign-in (server/portal/client.php?sso)
    open_once(), opened()   the one-time addresses of a trial sign-in and of linking an account
    going(), link_them()    the page such an address' browser is back on: the person it named linked, or the service asked again
"""

import contextlib
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import unicodedata

from .. import shared
from ..data.db import DbError
from . import events, flows, ldap, limits, links, mapping, oidc, providers, reach
from .errors import WHYS, SignInError

# The path every provider is told to come back to, after the server's address.
CALLBACK = "/opendmtq/sso/callback"

# How long the launcher's code waits for its exchange, in seconds: it asks in the moment the browser reaches it.
CODE_LIFE = 60
# How long a one-time sign-in of the players' site works (server/portal/auth.php ONCE_LIFE).
SITE_LINK_LIFE = 60
# ShownOnce's kinds of this module.
CODE_KIND = "sso_launcher"
OPEN_KIND = "sso_open"
GOING_KIND = "sso_going"
TRIAL_KIND = "sso_trial"
ADMIN_KIND = "sso_admin"
TOLD_KIND = "sso_told"
FROM_KIND = "sso_from"
# How long the address that links an account works (a message someone reads tomorrow), and a trial's.
LINK_LIFE = 7 * 86400
TRIAL_LIFE = 600
# How long the page that such an address' browser came back to may stand before one of its buttons is pressed.
GOING_LIFE = 3600

# The longest the directories are waited for at a door with a password, all of them together, in seconds: the site's page
# and the launcher stand still that long, and the accounts of this server never wait for it (they are looked at first).
CHECK_SECONDS = 3

# How many sign-ins one address may begin in ten minutes: each is a row here. Enough for everyone of an event who comes
# through one router, or through a Docker that shows every visitor as one address.
STARTS, STARTS_WITHIN = 600, 600
STARTS_DOOR = "sso"

# The longest a typed ID is (a user principal name of Active Directory is at most 113 characters, an address 254; the
# accounts' key here holds 191), and the form of the logins directories give: letters, digits and the signs . _ - and, for a
# name with its domain, one @. What is typed in another form and is nobody's may be a password in the wrong field.
LOGIN_MOST = 191
LOGIN = re.compile(r"[^\W_][\w.-]{0,63}(?:@[^\W_][\w.-]*)?\Z")

# The database's two errors: SQLite's own and the network servers'.
DB_ERRORS = (sqlite3.Error, DbError)

# The errors of an authorization answer that mean that the person, not the provider, ended it there.
GIVEN_UP = ("access_denied", "login_required", "consent_required", "interaction_required", "user_cancelled")

# What an ID token says of itself, not of the person: left out of what a trial sign-in shows.
BOOKKEEPING = ("iss", "aud", "azp", "exp", "iat", "nbf", "nonce", "at_hash", "c_hash", "s_hash", "auth_time", "sid", "typ", "acr",
               "amr", "jti", "session_state", "uti", "rh", "ver", "aio")


class Arrived:
    """What a sign-in came to. outcome, why: errors.py's names (ok and ""); door: where it was begun; provider: its id, name:
    its name; who: the person there; account, admin, made: what they are here (mapping.Settled); carry: what the door gave
    start(); values: what the words of why take; tried: what a trial sign-in shows (trial_result()'s form), None at every other
    door; going: what a one-time address' page goes on with (going()), "" at every other door; counts: of an ID and a password typed
    at a door, whether they stay counted as a wrong try there."""

    def __init__(self, outcome, why="", door="", provider="", name="", who="", account="", admin=False, made=False, carry=None, values=None):
        self.outcome = outcome
        self.why = why
        self.door = door
        self.provider = provider
        self.name = name
        self.who = who
        self.account = account
        self.admin = admin
        self.made = made
        self.carry = dict(carry or {})
        self.values = dict(values or {})
        self.tried = None
        self.going = ""
        # A locked person is told so whatever was typed.
        self.counts = outcome == "wrong" or why == "person_locked"

    @property
    def ok(self):
        """Whether the person is signed in."""
        return self.outcome == "ok"

    def public(self):
        """The internal check's answer (POST /opendmtq/sso/check): nothing the door may not know."""
        return {"outcome": self.outcome, "why": self.why, "account": self.account, "provider": self.provider, "name": self.name,
                "counts": self.counts, **({"minutes": self.values["minutes"]} if self.why == "person_tries" else {})}


def return_url(base, key):
    """This server's return address for a provider: base (https://host[:port], or http), CALLBACK and the provider's own key, so
    that what one of them sends back is never taken for another's, and no other service learns a code that is not its."""
    return f"{base.rstrip('/')}{CALLBACK}/{key}"


def is_login(text):
    """Whether a typed text can be an ID at all: 1 to 191 characters with no space, line end or control character in it. A
    pasted password or a whole line is none, and is given to no provider."""
    return bool(text) and len(text) <= LOGIN_MOST and not any(unicodedata.category(c)[0] in "CZ" for c in text)


def start(db, provider_id, door, base, carry=None, mark="", address="", other=False):
    """A browser about to leave for an OpenID Connect provider: (the address to send it to, the mark to keep in its cookie
    flows.COOKIE). mark: the one it has already ("" or one that is none: a new one). carry: the admin pages' and the site's
    {"next": a path}, the launcher's {"port", "challenge"}, opened()'s own for a trial ("test") and a link. address: the
    visitor's, for the count of what one address begins ("": not counted). other: the provider is to ask who signs in, whomever it
    knows that browser by. Raises SignInError provider_gone, provider_off (a trial and a link pass it), door_closed,
    too_many, secret_*, and what oidc.ready() raises: a provider that does not answer now is said before anyone is sent there."""
    provider = _for_browser(db, provider_id, door)
    if address:
        if shared.tries(db, STARTS_DOOR, address, STARTS_WITHIN) >= STARTS:
            raise SignInError("too_many")
        shared.note_try(db, STARTS_DOOR, address, at_admin=0, window=STARTS_WITHIN)
    problem = provider.problem(db)
    if problem:
        # It could not finish what begins here: said before the person types a password there.
        raise SignInError(problem, library="PyJWT", secret="client_secret")
    if not flows.MARK.match(mark or ""):
        mark = flows.new_mark()
    # The provider itself first: where it does not answer, nothing was begun.
    try:
        oidc.ready(provider, db)
    except SignInError as error:
        e = error
        if not getattr(e, "again", False):
            # Nobody gets as far as signing in there: its record and its tile say why.
            _quietly(lambda: events.note(db, provider.id, door, e.outcome, e.why, address=address, values=e.values))
        raise
    flow = flows.begin(db, provider.id, door, return_url(base, provider.key), carry or {}, mark)
    return oidc.authorize_url(db, provider, flow, other), mark


def _for_browser(db, provider_id, door):
    """The OpenID Connect provider of an id, when it signs people in at door now (a trial and a link work with one that is
    off). Raises provider_gone, provider_off, door_closed."""
    provider = providers.one(db, provider_id)
    if provider is None or provider.kind != "oidc":
        raise SignInError("provider_gone")
    if door in ("test", "link"):
        return provider
    if not provider.on:
        raise SignInError("provider_off")
    if door not in provider.doors:
        raise SignInError("door_closed", door=door)
    return provider


def back(db, query, mark, owner="", address="", key=""):
    """A browser back from a provider: an Arrived. query: the callback's own (state, code or error); key: whose return address it
    came to; mark: its cookie's; owner: the owner's ID; address: the visitor's. Never raises for the sign-in itself: a state that is none, a person who
    said no, a token that does not check and an account that may not sign in are each an outcome, noted in the record where a
    provider is known. door "" where nothing is known of the sign-in (ran_out). An account's link is not made here: ok is that it
    can be (link_them() makes it), and ran_out that its address was used meanwhile."""
    try:
        flow = flows.take(db, str(query.get("state") or "")[:oidc.LONGEST], mark if flows.MARK.match(mark or "") else "")
    except SignInError as e:
        return Arrived(e.outcome, e.why)
    except DB_ERRORS:
        return Arrived("down", "database")
    # again: the answer of a provider that is not asked just now, which was noted when it was.
    provider, person, account, tried, again = None, None, "", None, False
    try:
        provider = _for_browser(db, flow.provider, flow.door)
        if not flow.return_url.endswith(f"{CALLBACK}/{key}"):
            # Sent on by another service, to have its code taken to this one: neither is asked anything.
            raise SignInError("other_return", return_url=flow.return_url)
        person = _who_is_back(db, provider, flow, query)
        # It sent the browser to this address: that one is registered there.
        _quietly(lambda: providers.note_return(db, provider.id, flow.return_url))
        if flow.door == "test":
            tried = _trial(db, provider, person, owner)
            arrived = _arrived("ok", "", flow, provider, person)
        elif flow.door == "link":
            # Looked at alone: whoever sits there reads whom it would link before it does. A service may have let somebody in
            # without a question (signed in there already, or by the computer itself), whatever it was asked.
            account = str(flow.carry.get("account") or "")
            if not _link_stands(db, flow.carry):
                raise SignInError("ran_out")
            if mapping.role_of(provider.rules, person) == "refuse":
                # Linked, they could not sign in with it: the address is for somebody who can.
                raise SignInError("rules_refuse", login=person.who)
            account = links.may_link(db, provider.id, person.subject, account, person.who, flow.carry.get("since"), owner)
            arrived = _arrived("ok", "", flow, provider, person, account=account)
        else:
            settled = mapping.settle(db, provider, person, owner, flow.door)
            arrived = _arrived("ok", "", flow, provider, person, account=settled.account, admin=settled.admin, made=settled.made)
    except SignInError as error:
        e = error
        if person is not None and not account:
            with contextlib.suppress(*DB_ERRORS):
                account = links.account_of(db, provider.id, person.subject) or ""
        arrived = _arrived(e.outcome, e.why, flow, provider, person, account=account, values=e.values)
        if flow.door == "test":
            tried = _failed_trial(person, e)
        again = getattr(e, "again", False)
    except DB_ERRORS:
        arrived = _arrived("down", "database", flow, provider, person)
    if tried is not None:
        arrived.tried = tried
        _quietly(lambda: _keep_result(db, flow.carry, tried))
    if flow.door in ("test", "link"):
        with contextlib.suppress(*DB_ERRORS):
            arrived.going = keep_going(db, flow.carry, mark, person if flow.door == "link" and arrived.ok else None)
    if provider is not None and not again and not (flow.door == "link" and arrived.ok):
        came, why, values = arrived.outcome, arrived.why, arrived.values
        if came == "ok" and tried is not None and not tried["ok"]:
            # A trial that came to its end: what a sign-in of that person would have come to.
            came, why, values = WHYS[tried["why"]][0], tried["why"], tried["values"]
        _quietly(lambda: events.note(db, provider.id, flow.door, came, why, arrived.who, arrived.account, address, values))
    return arrived


def _arrived(outcome, why, flow, provider, person, **more):
    """The Arrived of a browser's sign-in."""
    return Arrived(outcome, why, flow.door, flow.provider, provider.name if provider is not None else "",
                   person.who if person is not None else "", carry=flow.carry, **more)


def _quietly(work):
    """work(), and nothing said where the database does not take it: what a sign-in came to does not hang on its record."""
    with contextlib.suppress(*DB_ERRORS):
        work()


def _who_is_back(db, provider, flow, query):
    """The Person a browser came back as. Raises SignInError for an answer that says no, or is not the provider's."""
    error = str(query.get("error") or "")
    if error:
        # Its short code alone: what stands beside it is the provider's free text, or anyone's who made such an address.
        raise SignInError("cancelled") if error in GIVEN_UP else SignInError(
            "provider_error", error=error if oidc.CODE.match(error) else "error")
    said, named = oidc.discover_for_sign_in(provider, db), query.get("iss")
    if named is None and said.get("authorization_response_iss_parameter_supported") is True:
        named = ""
    if named is not None and named != provider.settings["issuer"]:
        # Another provider's answer, brought here to be taken for this one's (RFC 9207).
        raise SignInError("token_issuer", given=provider.settings["issuer"], named=str(named)[:300])
    code = str(query.get("code") or "")
    if not code or len(code) > oidc.LONGEST:
        raise SignInError("bad_request", field="code")
    return oidc.finish(db, provider, flow, code)


def _trial(db, provider, person, owner):
    """What a trial sign-in shows, on the sheet that waits for it and in the browser it was made in: who it was, and what the
    rules and the accounts here make of them. Nothing of theirs is changed or made."""
    role, account = mapping.role_of(provider.rules, person), links.account_of(db, provider.id, person.subject)
    new = account is None and role != "refuse" and provider.make_accounts
    if new:
        taken = lambda name: name.casefold() == owner.casefold() or mapping.is_taken(db, name)
        account = mapping.free_id(mapping.id_base(person), taken)
    why = "rules_refuse" if role == "refuse" else "no_account" if account is None else ""
    return {"ok": not why, "why": why, "values": {"login": person.who} if why else {}, "who": person.who, "email": person.email,
            "groups": person.groups, "claims": {k: v for k, v in person.claims.items() if k not in BOOKKEEPING}, "role": role,
            "account": account or "", "new": new}


def _failed_trial(person, e):
    """A trial sign-in that did not go through, with why."""
    return {"ok": False, "why": e.why, "values": e.values, "who": person.who if person is not None else "", "email": "",
            "groups": [], "claims": {}, "role": "", "account": "", "new": False}


def trial_stopped(db, carry, e):
    """A trial sign-in that could not even begin (start() raised e), kept for the sheet that waits for it: what trial_result()
    gives."""
    result = _failed_trial(None, e)
    _quietly(lambda: _keep_result(db, carry, result))
    return result


def _keep_result(db, carry, result):
    """A trial's result kept under the token that open_once() handed on, in the place of the one before it: the same trial may be
    made again with another account."""
    hashed = str(carry.get("result") or "")
    if hashed:
        db.execute("DELETE FROM ShownOnce WHERE token_hash = ?", (hashed,))
        shared.keep_once(db, TRIAL_KIND, result, TRIAL_LIFE, hashed=hashed)


# ------------------------------------------------------------------------------------------------ an ID and a password

# How much each refusal says, where several directories were asked: the most telling one is the answer.
TELLS = {"nobody": 0, "several": 2, "password_wrong": 3, "person_tries": 4, "person_stopped": 4, "person_locked": 5}


def check_password(db, login, password, door, owner="", address=""):
    """An ID and a password asked of the directories that serve door: an Arrived. An account that is linked to a directory's
    person is that person's, by the login they have there now; another ID is asked of each directory in the owner's order
    until one of them signs it in, or knows the password and lets them in nowhere. A directory that does not answer is passed
    over, and the outcome is "down" only where none of the others knew them. Only for an ID no account here has a password of:
    the caller looks at the accounts first. The owner's ID, an ID that is none (is_login) and one that asks_directories() has
    no directory for are "wrong", unasked. Never more than CHECK_SECONDS in all.

    A person's wrong passwords are counted whatever address they come from (limits.py): a directory is not asked for someone who
    had too many, nor for one whom one more would lock there, and the answer is person_tries with the minutes, or person_stopped
    where no time sets the directory's count back.

    counts says whether the door keeps the try counted as a wrong one. Where no directory answered it does not for a person
    whose password is at a directory alone; it does for an ID with a password here, which was wrong: that one could be guessed
    without end else, for as long as a directory is away."""
    best = Arrived("wrong", "nobody", door)
    if not password or not is_login(login) or login.casefold() == owner.casefold():
        return best
    try:
        asked, own = _whom(db, login, door)
    except DB_ERRORS:
        return Arrived("down", "database", door)
    if asked:
        # The first sign-in of a start loads the library, which takes seconds on a slow PC: not out of the directories' time.
        with contextlib.suppress(SignInError):
            ldap.library()
        until = reach.within(CHECK_SECONDS)
    strangers = []
    for n, (provider, name, subject) in enumerate(asked):
        # Each its share of the time left: one that hangs leaves the next its own.
        share, limit = reach.within(max(0.0, until - time.monotonic()) / (len(asked) - n)), limits.Limit(db, provider, name)
        arrived, noted = _ask_one(db, provider, name, subject, password, door, owner, share, limit)
        if noted:
            _quietly(lambda: events.note(db, provider.id, door, arrived.outcome, arrived.why, arrived.who, arrived.account, address,
                                         arrived.values))
        if arrived.outcome in ("ok", "off", "not_allowed") and arrived.why != "person_locked":
            # Their password was right there: no other directory is asked for them, and one that does not know them had no wrong one.
            for other in strangers:
                _quietly(other.unasked)
            return arrived
        if arrived.why == "nobody":
            strangers.append(limit)
        if _tells(arrived) > _tells(best):
            best = arrived
    best.counts = best.counts or own
    return best


def _tells(arrived):
    """How much a refusal says: a directory that did not answer says more than one that knows nobody of the ID, and less than
    one that does."""
    return TELLS.get(arrived.why, 1)


def _whom(db, login, door):
    """Who is asked for a typed ID, in order: [(the directory, the login to ask it for, the subject it must be or "")]; and
    whether the ID has a password of its own here. The directory that signed this login in last is the first: of two that both
    know one, the other would be shown a password that is not its person's, and count it against them."""
    here = providers.serving(db, door, "ldap")
    row = db.row("SELECT name, pass FROM SiteUser WHERE name = ?", (login,)) if here else None
    out, last = [], links.last_by_login(db, login) if here else {}
    if row is not None:
        for link in links.of_account(db, row[0]):
            # What they are called there now, where that is not what they are called here (sena-2, a new ID on MY PAGE).
            out += [(p, link["name"] or login, link["subject"]) for p in here if p.id == link["provider"]]
            last[(link["provider"], link["subject"])] = link["last_at"] or 0
    if row is None or mapping.is_external(row[1]):
        # Nobody's ID here, or one without a password: whoever has that login there.
        seen = {(p.id, name.casefold()) for p, name, _ in out}
        out += [(p, login, "") for p in here if (p.id, login.casefold()) not in seen]
    # (In the order they are in already where none of them did, or at one moment.)
    out.sort(key=lambda one: -last.get((one[0].id, one[2]), 0))
    return out, row is not None and not mapping.is_external(row[1])


def _ask_one(db, provider, name, subject, password, door, owner, until, limit):
    """One directory asked for one person: (the Arrived, whether it goes into the record)."""
    person, account = None, ""
    try:
        problem = provider.problem(db)
        if problem:
            # Its tile says so already; nobody was asked.
            return Arrived("down", problem, door, provider.id, provider.name), False
        person = ldap.check(db, provider, name, password, until, limit)
        if subject and person.subject != subject:
            # Another person has that login there now: the account is not theirs.
            person = None
            raise SignInError("nobody", login=name)
        came = mapping.settle(db, provider, person, owner, door)
        return Arrived("ok", "", door, provider.id, provider.name, person.who, came.account, came.admin, came.made), True
    except SignInError as e:
        if person is not None:
            with contextlib.suppress(*DB_ERRORS):
                account = links.account_of(db, provider.id, person.subject) or ""
        return (Arrived(e.outcome, e.why, door, provider.id, provider.name, _who_typed(e, person, name), account, values=e.values),
                not getattr(e, "again", False))
    except DB_ERRORS:
        return Arrived("down", "database", door, provider.id, provider.name), False


def _who_typed(e, person, name):
    """Whom the record names for a refusal: the person; the login the directory itself calls them by; or what was typed, where
    it has the form of a login: a password typed into the ID's field is in no record."""
    if person is not None:
        return person.who
    if e.outcome in ("wrong", "off") and e.why not in ("nobody", "several"):
        return str(e.values.get("login") or "")
    return name if LOGIN.match(name) else ""


def asks_directories(db, login, row):
    """Whether a typed ID goes to the directories once the accounts here did not sign it in: there is a directory that serves
    someone, and the ID has no account (row None), one without a password of its own, or one that is linked to a directory's
    person. An account with its own password and no link never has a typed password sent anywhere, and neither has a text
    that can be no ID. row: {"name", "pass"}."""
    if not is_login(login):
        return False
    here = {p.id for p in providers.listed(db) if p.on and p.kind == "ldap"}
    if not here:
        return False
    if row is None or mapping.is_external(row["pass"]):
        return True
    return any(link["provider"] in here for link in links.of_account(db, row["name"]))


def known_elsewhere(db, login, account="", owner=""):
    """Whether a directory in use knows a new ID as someone's whose account here it is not: with that ID taken, their right
    password would be a wrong one here. account: the account that is to get it ("" for a new one); owner: the owner's ID. Only
    directories that make accounts count: elsewhere the owner makes them, under people's own IDs. Never more than CHECK_SECONDS;
    a directory that does not answer, or cannot be asked, knows nobody."""
    if not is_login(login) or login.casefold() == owner.casefold():
        return False
    with contextlib.suppress(*DB_ERRORS):
        here = [p for p in providers.listed(db) if p.on and p.kind == "ldap" and p.make_accounts and not p.problem(db)]
        if here:
            with contextlib.suppress(SignInError):
                ldap.library()
        until = reach.within(CHECK_SECONDS)
        for n, provider in enumerate(here):
            try:
                person = ldap.find(db, provider, login, reach.within(max(0.0, until - time.monotonic()) / (len(here) - n)))
                if not account or (links.account_of(db, provider.id, person.subject) or "").casefold() != account.casefold():
                    return True
            except SignInError as e:
                if e.why == "several":
                    # Whoever of them: none can sign in by it, and none is to.
                    return True
    return False


# ------------------------------------------------------------------------------------------------ what a door gets

def site_link(db, account, page):
    """A one-time sign-in of the players' site for account (OneTimeLink, as client.php?link makes them): the token login.php
    takes in a form's field "once", within a minute. page: where it goes on to, a path of the site."""
    token, now = secrets.token_urlsafe(32), int(time.time())
    db.execute("DELETE FROM OneTimeLink WHERE expires < ?", (now,))
    db.execute("INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (?, ?, ?, ?)",
               (hashlib.sha256(token.encode("ascii")).hexdigest(), account, page, now + SITE_LINK_LIFE))
    return token


def launcher_code(db, account, provider_id, challenge):
    """The launcher's one-time code for a sign-in that ended: kept as ShownOnce CODE_KIND {"account", "provider",
    "challenge"} for CODE_LIFE seconds, found by the code's SHA-256 alone."""
    return shared.keep_once(db, CODE_KIND, {"account": account, "provider": provider_id, "challenge": challenge}, CODE_LIFE)


def open_once(db, base, what, provider_id, account="", lang=""):
    """A one-time address for a browser: {"url": base/opendmtq/sso/open#<key>, "expires", "result"}. what "trial": a trial
    sign-in through the provider, on or off, that signs nobody in; result is the token trial_result() takes. what "link": the
    account linked to whoever signs in through the provider there (result ""). The key is behind the #: no server's log, no
    message's preview and no other site ever has it. lang: the language of whoever made it, for a browser that has none chosen
    here. Raises SignInError provider_gone, no_account."""
    if what not in ("trial", "link"):
        raise ValueError(what)
    provider = _for_browser(db, provider_id, "test" if what == "trial" else "link")
    since = links.made_at(db, account) if what == "link" else None
    if what == "link" and since is None:
        raise SignInError("no_account", login=str(account))
    life = TRIAL_LIFE if what == "trial" else LINK_LIFE
    result = secrets.token_urlsafe(24) if what == "trial" else ""
    # The result's token as its hash: what is kept here finds nobody's result.
    key = shared.keep_once(db, OPEN_KIND, {"do": what, "provider": provider.id, "account": str(account), "since": since,
                                           "result": shared.token_hash(result) if result else ""}, life)
    return {"url": f"{base.rstrip('/')}/opendmtq/sso/open{f'?lang={lang}' if lang else ''}#{key}", "expires": int(time.time()) + life, "result": result}


def opened(db, key, look=False):
    """What a one-time address was made for, taken: {"do": "trial" | "link", "provider", "account", "since", "result"}, or None
    for a key that is none, was used or ran out, and for a link whose account is gone or has another ID by now: whoever has
    that ID is someone else. Its way on is start() with the door "test" or "link" and it as carry. look: only looked at, for
    the page that says what it is before the person goes on; "once" in it is what back() finds it by, to use it up with the link
    it makes."""
    kept = (shared.look_once if look else shared.take_once)(db, OPEN_KIND, key)
    if kept is not None and look:
        kept["once"] = shared.token_hash(key)
    if kept is not None and kept["do"] == "link" and links.made_at(db, kept["account"]) != kept["since"]:
        return None
    return kept


def keep_going(db, carry, mark, person=None):
    """What opened() gave, kept for the page the browser with mark stands on: the token its buttons send. person: whom the provider
    signed in, where the page asks whether to link them."""
    return shared.keep_once(db, GOING_KIND, {**carry, "fit": flows.challenge_of(mark) if flows.MARK.match(mark or "") else "",
                                             "subject": person.subject if person else "", "who": person.who if person else ""}, GOING_LIFE)


def going(db, token, mark):
    """What keep_going() kept, left where it is (a page's button may be pressed twice), or None: none such, older than an hour, or
    another browser's. Its way on is link_them(), or start() again with it as carry."""
    kept = shared.look_once(db, GOING_KIND, token)
    fits = kept is not None and flows.MARK.match(mark or "") and hmac.compare_digest(str(kept["fit"]), flows.challenge_of(mark))
    return kept if fits else None


def _link_stands(db, carry):
    """Whether the one-time address of an account's link was not used yet."""
    return db.value("SELECT 1 FROM ShownOnce WHERE token_hash = ? AND kind = ?", (str(carry.get("once") or ""), OPEN_KIND)) is not None


def link_them(db, kept, owner="", address=""):
    """The person whom a link's page named, linked to its account: an Arrived, noted in the record. kept: going()'s, with a person in
    it. The address is used up with it; what is refused (links.link()) leaves it as it was. Pressed twice, it is made once and
    said twice."""
    account, came = str(kept["account"]), ("ok", "", {})
    theirs = links.account_of(db, kept["provider"], kept["subject"]) or ""
    if not _link_stands(db, kept) and theirs.casefold() == account.casefold():
        return Arrived("ok", "", "link", kept["provider"], who=kept["who"], account=theirs)
    try:
        account = links.link(db, kept["provider"], kept["subject"], account, kept["who"], kept.get("since"), owner, str(kept.get("once") or "none"))
    except SignInError as e:
        came = (e.outcome, e.why, e.values)
    _quietly(lambda: events.note(db, kept["provider"], "link", came[0], came[1], kept["who"], account, address, came[2]))
    return Arrived(came[0], came[1], "link", kept["provider"], who=kept["who"], account=account, values=came[2])


def keep_from(db, origin, mark=""):
    """The address on the server PC itself (http://localhost:8791) that a sign-in of the admin pages, or a sign-out, leaves from:
    the token its way on carries, so that no address can name another one. mark: the browser's there."""
    return shared.keep_once(db, FROM_KIND, {"from": origin, "fit": flows.challenge_of(mark) if mark else ""}, flows.LIFE)


def came_from(db, token):
    """keep_from()'s {"from": the address, "fit": the challenge of its browser's mark or ""}, or None. It stays for its ten
    minutes: a browser may load the way on twice."""
    return shared.look_once(db, FROM_KIND, token)


def admin_key(db, account, provider, page, fit):
    """A one-time key that signs the browser in to the admin pages as account at the address it began at, where that is
    another than the server's own (the server PC's localhost, to which the admin pages may be kept). fit: the challenge of
    the mark that browser has there (flows.challenge_of), so that nobody else's key fits it. provider: (its id, its name);
    page: where it goes on to."""
    return shared.keep_once(db, ADMIN_KIND, {"account": account, "provider": provider[0], "name": provider[1], "next": page,
                                             "fit": fit}, CODE_LIFE)


def admin_opened(db, key, mark):
    """admin_key()'s {"account", "provider", "name", "next"}, taken, or None: no such key, used, older than a minute, or for another
    browser."""
    kept = shared.take_once(db, ADMIN_KIND, key)
    fits = kept is not None and flows.MARK.match(mark or "") and hmac.compare_digest(str(kept["fit"]), flows.challenge_of(mark))
    return kept if fits else None


def keep_told(db, outcome, why, name, who, account=""):
    """What came of a sign-in that did not go through, kept for the sign-in page the browser goes back to, which says it once:
    a token for its address, which itself has nothing of the person."""
    return shared.keep_once(db, TOLD_KIND, [outcome, why, name, who, account], CODE_LIFE)


def told(db, token):
    """keep_told()'s [outcome, why, the service's name, who, the account], taken, or None."""
    return shared.take_once(db, TOLD_KIND, token)


def trial_result(db, token):
    """What came of a trial sign-in, once: None until it is back; then {"ok", "why", "values", "who", "email", "groups",
    "claims": {name: value} without the token's own bookkeeping, "role": what the rules make of them, "account": the account
    they have here or would get, "new": whether it would be made}. The token is open_once()'s."""
    return shared.take_once(db, TRIAL_KIND, token)
