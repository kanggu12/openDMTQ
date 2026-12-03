"""A sign-in through a provider put together, between the doors and the providers: what the /opendmtq/sso/ routes (admin/sso.py)
and the admin pages' own form call. Nothing here knows Flask or answers a browser: each function takes what came and says what
it came to, and notes it in the record (events.py).

    start()             a browser leaves for a provider
    back()              it is back: who it is here, or why not
    check_password()    an ID and a password no account here has, asked of the directories
    launcher_code()     the one-time code the PC launcher exchanges for its sign-in (server/portal/client.php?sso)
    open_once(), opened()   the one-time addresses of a trial sign-in and of linking an account
"""

from .. import shared

# The path every provider is told to come back to, after the server's address.
CALLBACK = "/opendmtq/sso/callback"

# How long the launcher's code waits for its exchange, in seconds: it asks in the moment the browser reaches it.
CODE_LIFE = 60
# ShownOnce's kinds of this module.
CODE_KIND = "sso_launcher"
OPEN_KIND = "sso_open"
TRIAL_KIND = "sso_trial"
# How long the address that links an account works (a message someone reads tomorrow), and a trial's.
LINK_LIFE = 7 * 86400
TRIAL_LIFE = 600

# The longest the directories are waited for at a door with a password, all of them together, in seconds: the site's page
# and the launcher stand still that long, and the accounts of this server never wait for it (they are looked at first).
CHECK_SECONDS = 3


class Arrived:
    """What a sign-in came to. outcome, why: errors.py's names (ok and ""); door: where it was begun; provider: its id, name:
    its name; who: the person there; account, admin, made: what they are here (mapping.Settled); carry: what the door gave
    start()."""

    def __init__(self, outcome, why="", door="", provider="", name="", who="", account="", admin=False, made=False, carry=None):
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

    @property
    def ok(self):
        """Whether the person is signed in."""
        return self.outcome == "ok"

    def public(self):
        """The internal check's answer (POST /opendmtq/sso/check): nothing the door may not know."""
        return {"outcome": self.outcome, "why": self.why, "account": self.account, "provider": self.provider, "name": self.name}


def return_url(base):
    """This server's return address: base (https://host[:port], or http) with CALLBACK."""
    return base.rstrip("/") + CALLBACK


def start(db, provider_id, door, base, carry=None, mark=""):
    """A browser about to leave for an OpenID Connect provider: (the address to send it to, the mark to keep in its cookie
    flows.COOKIE). mark: the one it has already ("" or one that is none: a new one). carry: the admin pages' and the site's
    {"next": a path}, the launcher's {"port", "challenge"}, opened()'s own for a trial and a link. Raises SignInError
    provider_gone, provider_off (a trial and a link pass it), door_closed, secret_*, and what oidc.authorize_url() raises."""
    raise NotImplementedError


def back(db, query, mark, owner="", address=""):
    """A browser back from a provider: an Arrived. query: the callback's own (state, code or error); mark: its cookie's;
    owner: the owner's ID; address: the visitor's. Never raises for the sign-in itself: a state that is none, a person who
    said no, a token that does not check and an account that may not sign in are each an outcome, noted in the record where a
    provider is known. door "" where nothing is known of the sign-in (ran_out)."""
    raise NotImplementedError


def check_password(db, login, password, door, owner="", address=""):
    """An ID and a password asked of the directories that serve door, in their order: an Arrived. The first directory that knows the person decides; one that does not answer is passed over, and the outcome is
    "down" only where none of the others knew them. Only for an ID no account here has a password of: the caller looks at
    the accounts first, and never gives the owner's ID (answered "wrong", unasked). Never more than CHECK_SECONDS in all."""
    raise NotImplementedError


def asks_directories(db, login, row):
    """Whether a typed ID goes to the directories once the accounts here did not sign it in: there is a directory that serves
    someone, and the ID has no account (row None), one without a password of its own, or one that is linked to a directory's
    person. An account with its own password and no link never has a typed password sent anywhere. row: {"name", "pass"}."""
    raise NotImplementedError


def site_link(db, account, page):
    """A one-time sign-in of the players' site for account (OneTimeLink, as client.php?link makes them): the token login.php
    takes in a form's field "once", within a minute."""
    raise NotImplementedError


def launcher_code(db, account, provider_id, challenge):
    """The launcher's one-time code for a sign-in that ended: kept as ShownOnce CODE_KIND {"account", "provider",
    "challenge"} for CODE_LIFE seconds, found by the code's SHA-256 alone."""
    return shared.keep_once(db, CODE_KIND, {"account": account, "provider": provider_id, "challenge": challenge}, CODE_LIFE)


def open_once(db, base, what, provider_id, account=""):
    """A one-time address for a browser: {"url": base/opendmtq/sso/open#<key>, "expires", "result"}. what "trial": a trial
    sign-in through the provider, on or off, that signs nobody in; result is the token trial_result() takes. what "link": the
    account linked to whoever signs in through the provider there (result ""). The key is behind the #: no server's log, no
    message's preview and no other site ever has it."""
    raise NotImplementedError


def opened(db, key):
    """What a one-time address was made for, taken: {"do": "trial" | "link", "provider", "account", "result"}, or None for a
    key that is none, was used or ran out."""
    return shared.take_once(db, OPEN_KIND, key)


def trial_result(db, token):
    """What came of a trial sign-in, once: None until it is back; then {"ok", "why", "values", "who", "email", "groups",
    "claims": {name: value} without the token's own bookkeeping, "role": what the rules make of them, "account": the account
    they have here or would get, "new": whether it would be made}. The token is open_once()'s."""
    return shared.take_once(db, TRIAL_KIND, token)
