"""The record of the sign-ins through the providers (SignInEvent): when, through which provider, at which door, who, the
account here and what came of it, for the provider's tile and its page. The names in it are the ones a person has at the
provider or typed; never a password, a token or a code. The daily clean-up keeps KEEP_DAYS of it and each provider's newest
KEEP_ROWS (server/game/src/data/maintenance.php, worker.py cleanup_python)."""

import json
import time

from .errors import OUTCOMES, WHYS

KEEP_DAYS = 30
KEEP_ROWS = 1000

# The doors a row may name: the three people sign in at, and the owner's two of the Sign-in page (a test's sign-in, an
# account being linked).
DOORS = ("admin", "site", "launcher", "test", "link")

# The longest of a reason's values that is kept (an address, a certificate's names).
VALUE_MOST = 500


def kept(values):
    """A reason's values as a row keeps them, JSON, "" for none: without the login, which the row has as its person (a typed
    text that may be a password is not even there)."""
    out = {k: v if isinstance(v, int) else str(v)[:VALUE_MOST] for k, v in (values or {}).items() if k != "login"}
    return json.dumps(out, ensure_ascii=False, sort_keys=True) if out else ""


def read(text):
    """What kept() made, as values again; {} for a text that is none."""
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def note(db, provider_id, door, outcome, why="", who="", account="", address="", values=None):
    """What came of a sign-in noted, and the provider's last good one (ok) or its own last failure (down: its tile's lamp)
    with it, in one transaction. why: a name of errors.WHYS, "" for ok; who: the person as the provider or the form names
    them; account: the account here, "" for none; values: what the reason's words take (SignInError.values)."""
    if outcome not in OUTCOMES or (why and why not in WHYS):
        raise ValueError(f"{outcome}/{why}")
    now, values = int(time.time()), kept(values)

    def work(tx):
        """The line and the provider's own two times, together."""
        tx.execute("INSERT INTO SignInEvent (at, provider, door, who, account, outcome, why, why_values, address) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (now, str(provider_id), str(door), str(who)[:255], str(account)[:255], outcome, why, values, str(address)[:64]))
        if outcome == "ok":
            tx.execute("UPDATE IdentityProvider SET ok_at = ? WHERE id = ?", (now, str(provider_id)))
        elif outcome == "down":
            # A wrong password or a refused person is no failure of the provider's.
            tx.execute("UPDATE IdentityProvider SET fail_at = ?, fail_why = ?, fail_values = ? WHERE id = ?",
                       (now, why, values, str(provider_id)))

    db.write("signin-events", work)


def listed(db, provider_id, most=20):
    """A provider's newest sign-ins, newest first: [{"at", "door", "who", "account", "outcome", "why", "values", "address"}].
    values: what the reason's words take, without the login: that is who."""
    names = ("at", "door", "who", "account", "outcome", "why", "values", "address")
    out = [dict(zip(names, tuple(row))) for row in
           db.rows("SELECT at, door, who, account, outcome, why, why_values, address FROM SignInEvent WHERE provider = ? "
                   "ORDER BY id DESC LIMIT ?", (str(provider_id), int(most)))]
    return [{**line, "values": read(line["values"])} for line in out]
