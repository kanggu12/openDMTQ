"""What the launcher and a server say to each other when a player signs in through one of the server's sign-in providers
(OpenID Connect: Keycloak, Microsoft Entra ID, Google...) in the PC's own browser: every name, path and rule of it, and
nothing else. The flow itself is browser_signin.py's, the requests server.py's.

  1. GET  /opendmtq/client.php?about           lists the providers this launcher may sign in with ("providers")
  2. the browser opens /opendmtq/sso/start     provider, door=launcher, port and challenge: the server sends the browser on
                                               to the provider, where the player signs in
  3. the browser comes back to this PC:        http://127.0.0.1:<port>/done, with a code that works once, or with an error's
                                               name instead, and the challenge as state: the mark of this sign-in's own answer
  4. POST /opendmtq/client.php?sso             the code and the verifier whose S256 is the challenge: what ?signin answers
                                               (the account, when it ends, the site's cookie), or an error's name

The code alone signs nobody in: only the launcher that made the challenge has its verifier (RFC 7636), so a code from
anywhere else signs this launcher in to nothing, and this launcher's code is of no use to anyone else. Neither the verifier
nor a code is ever kept, logged or shown.
"""

import base64
import hashlib
import re
import secrets
import urllib.parse

# ------------------------------------------------------------------------------------------------- names and paths

# Where the list is in ?about's answer, and its kinds: one that takes the player to its own page in the browser (a row
# without a kind is one), one whose ID and password go into the launcher's own form (an LDAP directory: the server asks it).
LIST = "providers"
IN_BROWSER, IN_FORM = "oidc", "ldap"
# The server's page the browser opens, and what it is asked for there.
START = "/opendmtq/sso/start"
DOOR = "launcher"
# The page of this PC the browser comes back to: its address alone (never the network's), the port the one listened on.
HOST, DONE = "127.0.0.1", "/done"
# Where the code is exchanged, and how long the server keeps a sign-in begun (seconds): the launcher waits as long.
EXCHANGE = "/opendmtq/client.php?sso"
WAIT = 600

# ------------------------------------------------------------------------------------------------- the providers

# The letters on a provider's button, by the kind of service the server says it is (preset), as the site's sign-in page has
# them; a service of another kind has the last.
MARKS = {"keycloak": "K", "entra": "E", "google": "G", "authentik": "A", "adfs": "FS", "okta": "O", "oidc": "ID"}

# What a provider's ID is (it goes into an address), how long a name may be, and how many are taken of a list.
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
NAME_CHARS, MOST = 60, 24
# What a name shows as a blank: breaks, and the marks that turn the writing round, which would change the words after it.
NOT_IN_A_NAME = re.compile("[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]+")


def providers(answer):
    """The providers an answer of ?about lists (listed); [] from a server that lists none (0.12.0 and before)."""
    return listed(answer.get(LIST) if isinstance(answer, dict) else None)


def shown(name):
    """A provider's name as the launcher shows it: one line, no mark that turns it round, NAME_CHARS at most."""
    return " ".join(NOT_IN_A_NAME.sub(" ", name).split())[:NAME_CHARS].strip()


def listed(rows):
    """A list of providers as the launcher keeps it: [{"id", "name", "kind"}] in the server's order, each with an ID that
    is one, a name to show and a kind this launcher knows; "preset" beside them where its mark is known (MARKS). Read with care, from a server as from the launcher's own
    settings file: the names go on a page, the IDs into an address."""
    found, seen = [], set()
    for row in rows[:MOST] if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("kind", IN_BROWSER) not in (IN_BROWSER, IN_FORM):
            # A kind a newer server has: no way in that this launcher knows.
            continue
        key, name = row.get("id"), row.get("name")
        if not isinstance(key, str) or not ID.match(key) or key in seen or not isinstance(name, str):
            continue
        name = shown(name)
        if name:
            seen.add(key)
            preset = row.get("preset")
            found.append(dict({"id": key, "name": name, "kind": row.get("kind", IN_BROWSER)},
                              **({"preset": preset} if isinstance(preset, str) and preset in MARKS else {})))
    return found


def mark(provider):
    """The letters on a provider's button."""
    return MARKS[provider.get("preset", IN_BROWSER)]


def in_browser(found):
    """Those that sign in on their own page in the browser: each has its button under the form."""
    return [p for p in found or () if p["kind"] == IN_BROWSER]


def in_form(found):
    """Those whose ID and password go into the form itself."""
    return [p for p in found or () if p["kind"] == IN_FORM]


# ------------------------------------------------------------------------------------------------- the browser's way


def secret():
    """A verifier: 32 random bytes as 43 letters, digits, - and _ (base64url)."""
    return secrets.token_urlsafe(32)


def challenge_of(verifier):
    """The S256 challenge of a verifier (RFC 7636): its SHA-256 as base64url without its padding."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def start_address(base, provider, port, challenge, other=False):
    """The address the browser opens to sign in with `provider` (its ID) at the server at `base`. `other`: the provider is
    asked for another account than the one it signs in without a question."""
    asked = {"provider": provider, "door": DOOR, "port": port, "challenge": challenge}
    return base + START + "?" + urllib.parse.urlencode(dict(asked, other="1") if other else asked)


# What a code is (it is sent on as it came), and an error's name.
CODE = re.compile(r"[A-Za-z0-9._~-]{16,512}\Z")
ERROR = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")


def returned(query, mark):
    """What the browser brought back in its address: (code, error, who), one of the first two as written once and well
    formed, the other None; neither for an answer that is none, or none of the sign-in with this `mark` (the challenge it
    began with). who: the provider's account an error is about, as the launcher shows a name, "" for none."""
    try:
        fields = urllib.parse.parse_qs(query, keep_blank_values=True, max_num_fields=16)
    except ValueError:
        return None, None, ""

    def one(name):
        values = fields.get(name) or []
        return values[0] if len(values) == 1 else None

    code, error = one("code"), one("error")
    code = code if code and CODE.match(code) else None
    error = error if error and ERROR.match(error) else None
    if (code and error) or not secrets.compare_digest((one("state") or "").encode("utf-8", "replace"), mark.encode("ascii")):
        # Both at once is no answer of the server's; another mark is another sign-in's, or any program's on this PC.
        code = error = None
    return code, error, shown(one("who") or "") if error else ""


def exchange_form(code, verifier):
    """What the code is exchanged with: the form's bytes."""
    return urllib.parse.urlencode({"code": code, "verifier": verifier}).encode("ascii")


# ------------------------------------------------------------------------------------------------- what went wrong

# The names of what a sign-in through a provider may end with, in the browser's address ("error") and in an answer of ?sso or
# ?signin ("error", with a directory's account in the form "why" too), each with its words in i18n.TEXT ({name}: the
# provider's) and its English sentence for the log, which names nobody. The server gives what a person may know of their own
# sign-in by its name, and one word for the rest. "banned" has more to say (the owner's reason, the ban's end): server.py
# words it as ?signin's.
NOT_ALLOWED = ("error.sso.not_allowed", "the server does not let this account of the provider's sign in")
OFF = ("error.signin.off", "this account is disabled and cannot sign in")
DOWN = ("error.sso.down", "the provider did not answer the server")
RAN_OUT = ("error.sso.expired", "the sign-in ran out or was used already")
GONE = ("error.sso.gone", "the server does not sign in with this provider any more")
REFUSALS = {
    # The player turned back on the provider's own page.
    "cancelled": ("error.sso.cancelled", "the sign-in was cancelled on the provider's page"),
    # The provider knows the person; this server's rules let others in, or no account here is theirs.
    "not_allowed": NOT_ALLOWED, "rules_refuse": NOT_ALLOWED, "not_admin": NOT_ALLOWED,
    "no_account": ("error.sso.no_account", "no account of the server is linked to this account of the provider's"),
    "no_free_id": ("error.sso.no_id", "the server could make no ID for this account of the provider's"),
    # The account it leads to is switched off on the Accounts page.
    "off": OFF, "account_off": OFF,
    # The account is there and may not sign in at the provider itself.
    "person_off": ("error.sso.person_off", "this account is switched off at the provider"),
    "person_expired": ("error.sso.person_expired", "this account has ended at the provider"),
    "person_locked": ("error.sso.person_locked", "this account is locked at the provider"),
    # One more wrong password would lock it there, and the directory counts until it signs in somewhere.
    "person_stopped": ("error.sso.person_stopped", "too many failed sign-ins of this account at the provider"),
    "password_expired": ("error.sso.person_password", "the provider wants a new password first"),
    # The provider did not answer the server: "down" in the browser's address, "provider_down" in an answer, where "down"
    # is the server's own trouble.
    "down": DOWN, "provider_down": DOWN,
    # Begun too long ago or in another browser; a code that ran out, was used or is none of this sign-in's.
    "ran_out": RAN_OUT, "code": RAN_OUT,
    # The provider was switched off or kept from this launcher since it last asked for the list.
    "provider_off": GONE, "door_closed": GONE,
    "token_time": ("error.sso.clock", "the clocks of the server and the provider are too far apart"),
    "too_many": ("error.sso.too_many", "too many sign-ins were begun: try again in ten minutes"),
    # What the provider sent did not hold (its token, its state): the owner sees why.
    "refused": ("error.sso.refused", "the server refused the provider's answer"),
}


# The refusals of one account, where the player may have another one at the provider.
ANOTHER = ("not_allowed", "rules_refuse", "no_account", "no_free_id", "off", "account_off")


def refusal(name):
    """The words' key and the English sentence of an error's name; a name this launcher does not know is the refusal
    that says the least."""
    return REFUSALS.get(name) or REFUSALS["refused"]


def refused(answer):
    """The name an answer of ?sso or ?signin refuses a provider's account with, or None: why, where it says, else its error.
    ("down" in an answer is the server's own trouble.)"""
    said = answer if isinstance(answer, dict) else {}
    return next((name for name in (said.get("why"), said.get("error"))
                 if isinstance(name, str) and name != "down" and name in REFUSALS), None)


def tone(error):
    """How a sign-in that did not come about is said, in the PC client and on the page the browser ends on: "warn" for one
    the player turned back from or left until its time ran out (how it stands, nothing that failed), else "bad"."""
    return "warn" if getattr(error, "key", None) in ("error.sso.cancelled", "error.sso.timeout") else "bad"
