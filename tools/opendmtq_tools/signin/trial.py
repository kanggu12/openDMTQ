"""The test of a provider, step by step as a sign-in goes: what was looked at, what passed, and where it stopped with why.
Nobody is signed in by it, no account is made, and a provider that is switched off (or one not kept yet) is tested as one
that is on.

The answer, one form for the page's drawing (the database's check is drawn from the same four states), the API and the
command line:

    {"ok": bool,                 every step passed or was not asked for
     "steps": [{"key", "state", "why", "values"}...],      the kind's steps, in order, every one of them
     "found": {...}}             what the test learned (below)

    state    "ok"    looked at and good; values name what was found ("fact", one of FACTS, with its words' values)
             "ask"   good so far, and a person's part comes next (a trial sign-in in a browser)
             "bad"   stopped here: why is a name of errors.WHYS and values are its words' values
             "skip"  not reached, or nothing was given for it (no login to try)

    found, OpenID Connect    {"issuer", "algorithms": [...], "scopes": [...] or None, "claims": [...] or None, "sign_out": bool}
    found, a directory       {"base": the place it names its own, "people": [logins], "more": bool, "person": {"login", "name",
                             "email", "groups"} or None, "role": what the rules make of them or ""}

words() gives a step its label, its note and what to do about it, in the page's language."""

from .errors import WHYS

# Each kind's steps: the key, and the reasons that stop there. A reason no step names stops at the first.
STEPS = {
    "oidc": (
        ("reach", ("bad_address", "name_unknown", "no_answer", "timeout")),
        ("tls", ("tls_authority", "tls_name", "tls_expired", "tls_none", "tls_failed", "ca_unreadable", "client_cert_needed",
                 "client_cert_refused", "client_cert_unreadable")),
        ("document", ("not_oidc", "issuer_differs", "issuer_shared", "no_code_flow")),
        ("keys", ("no_keys", "no_library")),
        # The client's ID and secret, tried with a code that is none: the provider says which of the two was wrong.
        ("client", ("client_wrong", "secret_missing", "secret_unreadable")),
        # The return address, where the provider says so before anyone signs in; what it takes and what this server has.
        ("return", ("return_refused", "return_https")),
        # A trial sign-in in a browser: "ask" until one came back, then "ok" with who, or why it did not.
        ("person", ()),
    ),
    "ldap": (
        ("reach", ("bad_address", "name_unknown", "no_answer", "timeout", "not_ldap")),
        ("tls", ("tls_authority", "tls_name", "tls_expired", "tls_none", "tls_failed", "ca_unreadable", "client_cert_needed",
                 "client_cert_refused", "client_cert_unreadable")),
        ("bind", ("bind_wrong", "bind_off", "bind_needed", "secret_missing", "secret_unreadable", "no_library")),
        ("base", ("base_unknown", "base_empty", "filter_bad", "referred")),
        # The login to try, where one was given: the person found, their password where that was given too.
        ("person", ("nobody", "several", "no_subject", "password_wrong", "person_off", "person_locked", "password_expired")),
        # What the rules make of them.
        ("rights", ("rules_refuse",)),
    ),
}


# The facts a good step may name (values["fact"]): its note is sso.fact_<fact>, with the step's other values filled in.
FACTS = ("ms", "tls", "plain", "issuer", "keys", "client", "client_unsure", "return", "try", "signed_in", "bind", "bind_none",
         "people", "people_more", "found", "admin", "player")


def step(key, state="skip", why="", **values):
    """One step of an answer."""
    return {"key": key, "state": state, "why": why, "values": values}


def answer(kind, passed, error=None, found=None):
    """An answer put together: passed ({"key": its values}) are the steps that were good, error (a SignInError) the one it
    stopped for, the steps after it not reached."""
    out = []
    stop = None
    if error is not None:
        names = [k for k, whys in STEPS[kind] if error.why in whys]
        # A reason no step names (the server's own database): where the test was.
        stop = names[0] if names else next((k for k, _ in STEPS[kind] if k not in passed), STEPS[kind][0][0])
    for key, _ in STEPS[kind]:
        if key == stop:
            out.append(step(key, "bad", error.why, **error.values))
        elif key in passed and not any(s["state"] == "bad" for s in out):
            values = dict(passed[key])
            out.append(step(key, values.pop("state", "ok"), **values))
        else:
            out.append(step(key))
    return {"ok": error is None, "steps": out, "found": dict(found or {})}


def words(say, one, name=""):
    """A step as a page or a terminal shows it: {"key", "state", "label", "note", "fix"}. say(key, **values) gives a line of
    the language (the pages' t(), strings.text for another); one: the step; name: the provider's. label: what is looked at;
    note: the fact that was found, or why it stopped; fix: what makes it pass ("" where the note says it already)."""
    key, why, values = one["key"], one["why"], one["values"]
    label = say(f"sso.step_{key}")
    if one["state"] == "bad":
        note, fix = why_words(say, why, name=name, **values), say(f"sso.fix_{why}", **_filled(why, values, name)) if why in FIXES else ""
    elif one["state"] == "skip":
        note, fix = "", ""
    else:
        fact = values.get("fact") or ""
        note, fix = say(f"sso.fact_{fact}", **{k: v for k, v in values.items() if k != "fact"}) if fact else "", ""
    return {"key": key, "state": one["state"], "label": label, "note": note, "fix": fix}


def _filled(why, values, name):
    """Every value a reason's words name, "" for one that was not given: words never show a {name}."""
    return {**{k: "" for k in WHYS.get(why, ("", ()))[1]}, "name": name, **values}


def why_words(say, why, name="", **values):
    """A reason in words (sso.why_<why>), for the owner's pages, the API's message and the command line. A door shows a
    stranger the outcome's words instead (sso.out_<outcome>), and why only for errors.PERSONS."""
    return say(f"sso.why_{why}", **_filled(why, values, name)) if why in WHYS else say("sso.why_other", detail=why)


# The reasons with a line of what makes them pass (sso.fix_<why>); the others say it themselves.
FIXES = ("no_answer", "timeout", "name_unknown", "tls_authority", "tls_name", "tls_none", "client_cert_needed", "no_library",
         "secret_missing", "secret_unreadable", "not_oidc", "issuer_differs", "issuer_shared", "client_wrong", "return_refused",
         "return_https", "token_time", "bind_wrong", "bind_needed", "base_unknown", "base_empty", "no_subject", "several",
         "rules_refuse", "no_account", "not_ldap")


def run(db, kind, fields, old=None, return_url="", login="", password=""):
    """The test of a provider as fields say it (providers.py's fields; what they leave out old's, the Provider being changed:
    its kept secrets are used for the ones not typed), kept or not. return_url: this server's return address now (OpenID
    Connect). login, password: a person to try in a directory ("" for either: that step is not asked for). Raises BadFields
    for fields no connection can be made with; everything else is in the answer."""
    raise NotImplementedError
