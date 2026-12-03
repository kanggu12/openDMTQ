"""The record of the sign-ins through the providers (SignInEvent): when, through which provider, at which door, who, the
account here and what came of it, for the provider's tile and its page. The names in it are the ones a person has at the
provider or typed; never a password, a token or a code. The daily clean-up keeps KEEP_DAYS of it and each provider's newest
KEEP_ROWS (server/game/src/data/maintenance.php, worker.py cleanup_python)."""

import json
import time

from .errors import OUTCOMES, WHYS

KEEP_DAYS = 30
KEEP_ROWS = 1000

# The doors a row may name: the three people sign in at, and the owner's two of the Sign-in page, at which nobody signs in (a trial,
# an account being linked).
DOORS = ("admin", "site", "launcher", "test", "link")
SIGN_INS = DOORS[:3]

# The reasons of a password that no directory was asked for.
NOT_ASKED = ("person_tries", "person_stopped")
# The provider's own failures that only a person who is known there comes to: a wrong password says nothing of them.
AFTER_THEM = ("no_subject", "group_unknown", "group_twice")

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
    """What came of a sign-in noted, and the provider's last good one (ok) or its own failure, its begin or its end (its tile's lamp),
    with it, in one transaction. A trial and a link are no sign-in: one that came through says that the provider answers, and not
    that someone signed in. why: a name of errors.WHYS, "" for ok; who: the person as the provider or the form names
    them; account: the account here, "" for none; values: what the reason's words take (SignInError.values)."""
    if outcome not in OUTCOMES or (why and why not in WHYS):
        raise ValueError(f"{outcome}/{why}")
    if why in NOT_ASKED:
        # To the person a wrong password like those before it; to the owner one that nobody looked at, and that may have been right.
        outcome = "refused"
    now, values = int(time.time()), kept(values)

    def work(tx):
        """The line and the provider's own two times, together."""
        tx.execute("INSERT INTO SignInEvent (at, provider, door, who, account, outcome, why, why_values, address) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (now, str(provider_id), str(door), str(who)[:255], str(account)[:255], outcome, why, values, str(address)[:64]))
        if outcome == "ok" and door in SIGN_INS:
            tx.execute("UPDATE IdentityProvider SET ok_at = ? WHERE id = ?", (now, str(provider_id)))
        if outcome == "down":
            fails(tx, provider_id, why, values)
        elif outcome in ("ok", "not_allowed"):
            answers(tx, provider_id)
        elif outcome in ("wrong", "off") and why not in NOT_ASKED:
            # It answers: a wrong password is an answer too.
            answers(tx, provider_id, but=AFTER_THEM)

    db.write("signin-events", work)


def fails(db, provider_id, why, values=""):
    """A provider's failure for its tile: why it cannot be asked now, and since when, which a later failure leaves as it is.
    values: what kept() made of the reason's."""
    db.execute("UPDATE IdentityProvider SET fail_at = COALESCE(fail_at, ?), fail_why = ?, fail_values = ? WHERE id = ?",
               (int(time.time()), why, values, str(provider_id)))


def answers(db, provider_id, but=()):
    """A provider that is asked again and answers: no failure of its is left, except those of but."""
    failing = db.value("SELECT fail_why FROM IdentityProvider WHERE id = ?", (str(provider_id),))
    if failing is not None and failing not in but:
        db.execute("UPDATE IdentityProvider SET fail_at = NULL, fail_why = NULL, fail_values = NULL WHERE id = ?", (str(provider_id),))


def listed(db, provider_id, most=20):
    """A provider's newest sign-ins, newest first: [{"at", "door", "who", "account", "outcome", "why", "values", "address"}].
    values: what the reason's words take, without the login: that is who."""
    names = ("at", "door", "who", "account", "outcome", "why", "values", "address")
    out = [dict(zip(names, tuple(row))) for row in
           db.rows("SELECT at, door, who, account, outcome, why, why_values, address FROM SignInEvent WHERE provider = ? "
                   "ORDER BY id DESC LIMIT ?", (str(provider_id), int(most)))]
    return [{**line, "values": read(line["values"])} for line in out]
