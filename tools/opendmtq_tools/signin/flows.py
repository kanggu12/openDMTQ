"""The sign-ins under way at an OpenID Connect provider (SignInFlow), ten minutes each: begun when the browser leaves for the
provider, taken once when it is back, by whichever replica it comes back to.

The state that goes to the provider and back is random (with its door's name after it, for a person whose sign-in ran out: it
is then known which page they left) and kept as a SHA-256 alone, together with the browser's own mark (a
cookie of /opendmtq/sso/ with a random value): someone else's finished sign-in, its address sent to a person, signs that
person in to nothing, as their browser has another mark. The nonce and the PKCE verifier never leave this server but for the
two places they are for."""

import base64
import hashlib
import json
import re
import secrets
import time

from .errors import SignInError

# How long a person has at the provider (a new account there, a second factor), in seconds.
LIFE = 600

# The cookie's name, and what a mark looks like: the value a browser has already is used again, so that two sign-ins begun in
# two tabs both end.
COOKIE = "opendmtq_sso"
MARK = re.compile(r"[A-Za-z0-9_-]{43}\Z")
STATE = re.compile(r"[A-Za-z0-9_-]{43}\.[a-z]+\Z")


class Flow:
    """A sign-in under way. state, nonce, verifier: what it was begun with (state only right after begin()); return_url: the
    return address it was sent with, which the code's exchange must name again; carry: what its door needs when the person is
    back ({"next"}, {"port", "challenge"}, {"account"}, {"show"})."""

    def __init__(self, provider, door, nonce, verifier, return_url, carry, state=""):
        self.provider = provider
        self.door = door
        self.nonce = nonce
        self.verifier = verifier
        self.return_url = return_url
        self.carry = carry
        self.state = state

    @property
    def challenge(self):
        """The verifier's S256 challenge, which goes to the provider with the browser."""
        return challenge_of(self.verifier)


def challenge_of(verifier):
    """A PKCE verifier's S256 challenge (RFC 7636): base64url of its SHA-256, no padding."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def door_of(state):
    """The door a state names, "" for one that is none. It opens nothing: where a sign-in is not known any more, it says which
    page the person came from."""
    return state.rpartition(".")[2] if STATE.match(state or "") else ""


def new_mark():
    """A browser's mark: 32 random bytes as the cookie holds them."""
    return secrets.token_urlsafe(32)


def _hash(state, mark):
    """What a sign-in's row is found by."""
    return hashlib.sha256(f"{state}.{mark}".encode("utf-8", "replace")).hexdigest()


def begin(db, provider_id, door, return_url, carry, mark):
    """A sign-in begun for the browser with mark: its Flow, state with it."""
    flow = Flow(str(provider_id), door, secrets.token_urlsafe(32), secrets.token_urlsafe(48), return_url, dict(carry),
                state=f"{secrets.token_urlsafe(32)}.{door}")
    now = int(time.time())

    def work(tx):
        """The ones that ran out go on the way, as the admin pages' sessions do at a sign-in."""
        tx.execute("DELETE FROM SignInFlow WHERE expires < ?", (now,))
        tx.execute("INSERT INTO SignInFlow (state_hash, provider, door, nonce, verifier, return_url, carry, expires) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (_hash(flow.state, mark), flow.provider, door, flow.nonce, flow.verifier, return_url,
                    json.dumps(flow.carry, ensure_ascii=False), now + LIFE))

    db.write("signin-flows", work)
    return flow


def take(db, state, mark):
    """The sign-in a browser came back for, once: its row goes with this look, and of two looks at one moment only the one
    whose delete took it has it. Raises SignInError ran_out for a state that is none, was taken, is older than LIFE or was
    begun in another browser (which of them cannot be told, and the person does the same in each)."""
    if not (state and mark):
        raise SignInError("ran_out")
    hashed = _hash(state, mark)
    row = db.row("SELECT provider, door, nonce, verifier, return_url, carry, expires FROM SignInFlow WHERE state_hash = ?", (hashed,))
    if row is None:
        raise SignInError("ran_out")
    db.execute("DELETE FROM SignInFlow WHERE state_hash = ?", (hashed,))
    if db.changes() != 1 or row[6] < time.time():
        raise SignInError("ran_out")
    try:
        carry = json.loads(row[5])
    except ValueError:
        carry = {}
    return Flow(row[0], row[1], row[2], row[3], row[4], carry if isinstance(carry, dict) else {})
