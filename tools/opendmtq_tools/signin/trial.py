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

import base64
import re
import secrets as randoms
import urllib.parse

from . import ldap, limits, mapping, oidc, providers, reach
from .errors import WHYS, BadFields, SignInError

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
        ("return", ("return_refused", "return_https", "sign_out_refused")),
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
        ("person", ("nobody", "several", "no_subject", "password_wrong", "person_off", "person_expired", "person_locked",
                    "person_tries", "person_stopped", "password_expired")),
        # What the rules make of them.
        ("rights", ("rules_refuse", "groups_cut", "group_unknown", "group_twice")),
    ),
}


# The facts a good step may name (values["fact"]): its note is sso.fact_<fact>, with the step's other values filled in.
FACTS = ("ms", "tls", "plain", "issuer", "keys", "client", "client_unsure", "return", "return_unsure", "try", "signed_in", "bind", "bind_none",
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
         "secret_missing", "secret_unreadable", "not_oidc", "issuer_differs", "issuer_shared", "no_keys", "client_wrong", "return_refused",
         "sign_out_refused", "return_https", "token_time", "bind_wrong", "bind_needed", "base_unknown", "base_empty", "no_subject", "several",
         "rules_refuse", "no_account", "not_ldap")


class Tried(providers.Provider):
    """A provider as a sheet has it now, kept or not: its settings and rules whole, its secrets the typed ones in clear, else
    the kept provider's."""

    def __init__(self, kind, fields, old):
        whole = providers.whole_fields(kind, fields, old)
        # An id of its own: nothing that is read for it stands for the kept provider, whose settings may be others.
        self.id = "trial-" + randoms.token_hex(8)
        self.kind, self.name, self.doors = kind, whole["name"], whole["doors"]
        self.settings, self.rules, self.make_accounts = whole["settings"], whole["rules"], whole["make_accounts"]
        # What the kept one came to last is its own.
        self.fail_why, self.fail_values = "", {}
        self.typed, self.old = fields.get("secrets") or {}, old

    def secret(self, db, name):
        """The secret in clear: as typed (an empty one is none), else as kept."""
        if name in self.typed or self.old is None:
            if self.typed.get(name):
                return self.typed[name]
            raise SignInError("secret_missing", secret=name)
        # (Only where it was typed for: the settings it is tried with may be others.)
        return self.old.secret(db, name, self.settings)

    def secret_or_empty(self, db, name):
        """The same, "" for none."""
        if name in self.typed or self.old is None:
            return self.typed.get(name) or ""
        return self.old.secret_or_empty(db, name, self.settings)


def run(db, kind, fields, old=None, return_url="", login="", password=""):
    """The test of a provider as fields say it (providers.py's fields; what they leave out old's, the Provider being changed:
    its kept secrets are used for the ones not typed), kept or not. return_url: this server's return address now (OpenID
    Connect). login, password: a person to try in a directory ("" for either: that step is not asked for). Raises BadFields
    for fields no connection can be made with; everything else is in the answer."""
    # What a connection is made of: a name that is not typed yet, or the doors, change nothing of it.
    bad = {k: v for k, v in providers.check_fields(kind, fields, old).items()
           if k.startswith(("settings", "secrets", "rules"))}
    if bad:
        raise BadFields(bad)
    tried = Tried(kind, fields, old)
    passed, found = {}, {}
    try:
        (_try_oidc if kind == "oidc" else _try_ldap)(db, tried, passed, found, return_url, login, password)
        error = None
        if old is not None:
            # Reached just now: the sign-ins that were answered without asking it ask it again.
            reach.forget(old.id)
    except SignInError as e:
        error = e
    finally:
        oidc.forget(tried.id)
    return answer(kind, passed, error, found)


def _try_oidc(db, tried, passed, found, return_url, login, password):
    """An OpenID Connect provider, as far as it can be tried without a person."""
    if not providers.library("oidc"):
        raise SignInError("no_library", library="PyJWT")
    seen, until = {}, reach.within(oidc.ANSWER_SECONDS)
    try:
        document = oidc.discover(tried, db, fresh=True, until=until, seen=seen)
    finally:
        # What was good on the way is said, where it stopped after it.
        if "ms" in seen:
            passed["reach"] = {"fact": "ms", "ms": seen["ms"]}
        if "version" in seen:
            passed["tls"] = {"fact": "tls", "version": seen["version"], "subject": seen["subject"]}
    if "version" not in seen:
        passed["tls"] = {"fact": "plain"}
    passed["document"] = {"fact": "issuer", "issuer": document["issuer"]}
    lists = {name: document.get(name) if isinstance(document.get(name), list) else None for name in ("scopes_supported", "claims_supported")}
    found.update(issuer=document["issuer"], algorithms=oidc.algorithms(document), scopes=lists["scopes_supported"],
                 claims=lists["claims_supported"], sign_out=bool(document.get("end_session_endpoint")))
    keys = oidc.keys(tried, db, fresh=True, until=until)
    if not found["algorithms"]:
        # It signs only in ways this server does not take.
        raise SignInError("no_keys", address=reach.at_of(*oidc.host_port(document["jwks_uri"])))
    passed["keys"] = {"fact": "keys", "n": len(keys)}
    passed["client"] = _try_client(db, tried, document, return_url)
    passed["return"] = {"fact": _try_return(db, tried, document, return_url), "return_url": return_url}
    _try_sign_out(db, tried, document, return_url)
    passed["person"] = {"state": "ask", "fact": "try"}


def _try_client(db, tried, document, return_url):
    """The client's ID and secret, tried with a code nobody was given: a provider that knows the client says that the code is
    wrong, one that does not says that the client is."""
    try:
        oidc.exchange(tried, db, document, "opendmtq-test", return_url, randoms.token_urlsafe(48))
    except SignInError as e:
        if e.why in ("code_refused", "return_refused"):
            return {"fact": "client", "client": tried.settings["client_id"]}
        if e.why == "provider_error" or (e.why == "client_wrong" and _authentik(document) and _return_alone(db, tried, document, return_url)):
            # It refused for a reason of its own before it looked at the client; or, as Authentik does, with the word for a wrong client
            # because of the address to come back to.
            return {"fact": "client_unsure"}
        raise
    return {"fact": "client_unsure"}


# A return address that no provider can know: the name is one that nobody can have.
NOBODYS = "https://opendmtq.invalid/opendmtq/sso/callback"


def _authentik(document):
    """Whether a document is Authentik's, whatever the owner chose: by the one token address of all its applications. (Keycloak's word for
    a wrong client is about the client, also where the return address is wrong beside it.)"""
    return urllib.parse.urlsplit(document["token_endpoint"]).path.endswith("/application/o/token/")


def _return_alone(db, tried, document, return_url):
    """Whether a provider's own page names the return address as what is wrong, and not the client."""
    if not oidc.asks_there(tried, document["authorization_endpoint"]):
        return False
    try:
        _ask_return(db, tried, document, return_url)
    except SignInError as e:
        return getattr(e, "named", False)
    return False


# How a provider's page names a return address it does not know (Keycloak: "Invalid parameter: redirect_uri", Authentik: "mismatching
# redirection URI").
NAMES_RETURN = re.compile(rb"redirect(?:ion)?[ _-]?ur[il]", re.I)


def _try_return(db, tried, document, return_url):
    """The return address, asked as a browser would begin a sign-in, without a person: "return" where the provider knows it. Some
    (Entra ID) show their sign-in page for any address, and the error after it: "return_unsure" where it answers one that cannot be
    registered just as this one."""
    if not providers.return_state(tried, return_url)["fits"]:
        raise SignInError("return_https", return_url=return_url)
    if not oidc.asks_there(tried, document["authorization_endpoint"]):
        return "return_unsure"
    answer = _ask_return(db, tried, document, return_url)
    try:
        return "return_unsure" if _ask_return(db, tried, document, NOBODYS) == answer else "return"
    except SignInError as e:
        # (One that sends an error to any address there is, or breaks, tells none from another.)
        return "return" if e.why == "return_refused" else "return_unsure"


def _try_sign_out(db, tried, document, return_url):
    """Where signing out here signs out there too: the same address as the one to come back to after it, which many keep in a list of
    its own (Zitadel, Okta). Asked as a browser that nobody is signed in with, so nobody is signed out."""
    url = oidc.sign_out_address(tried, document, return_url) if tried.settings["sign_out_there"] else ""
    if not url or not oidc.asks_there(tried, url):
        return
    try:
        status = oidc.ask(tried, db, url, headers={"Accept": "text/html"})[0]
    except SignInError:
        # On a host that this server does not reach, and the browser may.
        return
    if 400 <= status < 500:
        # People would end on that answer, still signed in there.
        raise SignInError("sign_out_refused", return_url=return_url)


def _error_in(query):
    """The code of the error that a provider's page is opened with, "" for none: as it is, or (Google) at the start of a message of its
    own, which is base64: a line feed, the code's length, the code."""
    if query.get("error") or not query.get("authError"):
        return query.get("error", "")
    said = query["authError"]
    try:
        message = base64.urlsafe_b64decode(said + "=" * (-len(said) % 4))
    except ValueError:
        return ""
    code = message[2:2 + message[1]] if message[:1] == b"\n" and len(message) > 1 else b""
    return code.decode("ascii") if re.fullmatch(rb"[a-z_]{3,60}", code) else ""


def _ask_return(db, tried, document, return_url):
    """What a provider answers a sign-in that comes back to an address: its status, and the page it goes on to. One that does not know
    the address says so on a page of its own, and sends nobody back there."""
    status, headers, body = oidc.ask(tried, db, oidc.address_for(tried, document, oidc.Nobody(return_url)), headers={"Accept": "text/html"})
    to = urllib.parse.urlsplit(headers.get("Location") or "")
    error = _error_in(dict(urllib.parse.parse_qsl(to.query))) if 300 <= status < 400 else ""
    if 300 <= status < 400 and (headers.get("Location") or "").startswith(return_url):
        # Sent straight back: with an error where something else of the request is not to its liking.
        if error and error not in ("login_required", "interaction_required"):
            raise SignInError("provider_error", error=error if oidc.CODE.match(error) else "error")
    elif error == "invalid_client":
        # Authelia's page for a client that is none of its.
        raise SignInError("client_wrong", client=tried.settings["client_id"])
    elif error or 400 <= status < 500:
        # Its own page says it, at that address or (Authelia, Ory Hydra, Google) at the one that it sends to with the error.
        refused = SignInError("return_refused", return_url=return_url)
        refused.named = bool(NAMES_RETURN.search(body) or NAMES_RETURN.search(to.query.encode()) or NAMES_RETURN.search(error.encode()))
        raise refused
    elif status >= 500:
        raise SignInError("provider_error", error=f"HTTP {status}")
    return status, to.netloc, to.path


def _try_ldap(db, tried, passed, found, return_url, login, password):
    """A directory, every one of its addresses; then who is in it, and the person to try where one is given."""
    urls = tried.settings["urls"]
    for url in urls:
        # Each on its own: a second server that was never right would show only when the first is down.
        seen = {}
        try:
            with ldap.Directory(tried, db, urls=[url], seen=seen):
                pass
        except SignInError as e:
            if e.why in ("timeout", "no_answer") and "ms" in seen and ldap.begins_encrypted(url):
                # StartTLS asked at the port for LDAPS: not a directory that is away.
                raise SignInError("not_ldap", address=e.values.get("address", "")) from e
            raise
        finally:
            # The first one's are shown; what was good on the way is said where it stopped after it.
            if "ms" in seen:
                passed.setdefault("reach", {"fact": "ms", "ms": seen["ms"]})
            if "version" in seen:
                passed.setdefault("tls", {"fact": "tls", "version": seen["version"], "subject": seen["subject"]})
    account = tried.settings["bind_dn"]
    passed["bind"] = {"fact": "bind", "account": account} if account else {"fact": "bind_none"}
    with ldap.Directory(tried, db, urls=urls[:1]) as directory:
        found.update(base=directory.base(), people=[], more=False, person=None, role="")
        found["people"], found["more"], lasting = ldap.people_in(directory)
        passed["base"] = {"fact": "people_more" if found["more"] else "people", "people": ", ".join(found["people"][:5])}
        if not lasting:
            # None of them could sign in: said before the first one tries.
            raise SignInError("no_subject", attribute=tried.settings["attr_id"])
        if not login:
            return
        # A person's wrong passwords count here as at every door, for the provider that is kept.
        limit = limits.Limit(db, tried.old, login) if password and tried.old is not None else None
        if limit is not None:
            limit.enter()
        person = ldap.ask(directory, login, password, limit)
    found["person"] = {"login": person.login, "name": person.name, "email": person.email, "groups": person.groups}
    found["role"] = mapping.role_of(tried.rules, person)
    passed["person"] = ({"fact": "signed_in", "who": person.who, "n": len(person.groups)} if password
                        else {"fact": "found", "who": person.who})
    if found["role"] == "refuse":
        raise SignInError("rules_refuse", login=person.who)
    passed["rights"] = {"fact": found["role"]}
