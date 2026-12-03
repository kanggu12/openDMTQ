"""The sign-in providers the owner set up (IdentityProvider): listed, added, changed, put in order, switched off and removed,
and their fields checked before any is kept. Every function takes the database's handle (shared.database(), the admin pages'
db()); the ones that write do so in one transaction under the providers' own guard, so that two pages or two replicas
changing at once leave one whole row after the other.

A provider's fields, as the page's sheet, the API and the command line give them and as public() answers them:

    kind            "oidc" or "ldap"; set when it is added, never changed
    name            what its button and its tile say (1 to 40 characters, no other provider's)
    doors           where it signs people in: any of "admin", "site", "launcher", at least one
    settings        presets.OIDC_SETTINGS' or presets.LDAP_SETTINGS' names; a name left out stays as it is
    secrets         {"client_secret" | "bind_password" | "client_key" | "client_key_password": the text}; a name left out stays
                    as it is, "" takes the secret away. Never answered: public() says "none", "set" or "unreadable" of each
    make_accounts   whether a new person gets an account at their first sign-in (else only accounts linked to them sign in)
    rules           {"rules": [...], "default": "player" | "refuse"} (mapping.py reads them)
    on              whether it signs anyone in; a provider is added switched off unless on says otherwise
    key             for a new OpenID Connect provider: the end of its own return address (letters, digits, hyphens), which is
                    registered there before it is added here; free_key()'s unless it says one. It is never changed
    links           for a change that makes it another service while accounts are linked to its people (other_service()):
                    "keep" where they are the same people, "drop" where they are others

A kept secret stays with the place it was typed for: a change (or a test) that sends it somewhere else needs it again.

The column off says it: 0 on, 1 switched off, 2 never switched on yet (a sheet that was closed before its end left it)."""

import collections
import ipaddress
import json
import re
import secrets as randoms
import time
import unicodedata
import urllib.parse

from . import certs, mapping, presets, reach, secrets
from .errors import BadFields, LinksAsked, SignInError
from .ldap import address_of

KINDS = ("oidc", "ldap")
DOORS = ("admin", "site", "launcher")
ROLES = ("admin", "player", "refuse")
GROUP_LOOKUPS = ("auto", "chain", "memberof", "search")

# The secrets each kind has.
SECRETS = {"oidc": ("client_secret", "client_key", "client_key_password"),
           "ldap": ("bind_password", "client_key", "client_key_password")}

# Why a field cannot be kept (BadFields.fields' values), for the words beside it.
FIELD_WHYS = (
    "missing",          # it must be filled
    "too_long",         # longer than it may be
    "too_many",         # more entries than it takes
    "bad_characters",   # characters it cannot hold
    "unknown",          # none of its choices, or no such field
    "other_kind",       # a field that only services of the other kind have (OpenID Connect's, a directory's)
    "wrong_type",       # a list where a text belongs, and the like
    "taken",            # another provider has that name
    "not_address",      # no address
    "not_https",        # an address on the internet without encryption
    "no_openid",        # scopes without openid: the provider would send no ID token
    "no_login_mark",    # a filter that does not say where the typed name goes ({login})
    "not_filter",       # a filter whose brackets do not close
    "not_dn",           # no place in a directory (dc=example,dc=com)
    "not_tries",        # no number of wrong passwords from 1 to 20
    "missing_file",     # a path this server cannot read
    "not_cert",         # no certificate
    "not_key",          # no private key
    "key_wrong",        # another certificate's key
    "key_password",     # an encrypted key its password does not open
    "needs_password",   # a service account with no password: a directory takes that for nobody at all
    "secret_again",     # kept for another address: it is typed again for this one
    "group_unknown",    # no group of that name in the directory
    "group_twice",      # several: which of them it is, by its place
)

# More providers than any sign-in page could show.
MOST = 20
NAME_MAX = 40
TEXT_MAX = 2000
RULES_MAX = 50
# The most wrong passwords an owner may let through to a directory in half an hour.
TRIES_MOST = 20

# The column off's number for a provider that was never on.
NEVER_ON = 2

# How long a save looks for the groups its rules name, and for the linked people by another attribute.
PLACES_SECONDS = 5
PEOPLE_SECONDS = 20

# The providers' guard: every change of one waits for the one before it, on every replica.
GUARD = "signin-providers"
# The end of a provider's return address: what the server's own doors pass on (server/entrypoint.sh, the host install's Apache).
KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")

# A place in a directory: one attribute and its value, then the rest.
DN = re.compile(r"[A-Za-z][A-Za-z0-9.-]*\s*=\s*[^,]+(?:,\s*[A-Za-z][A-Za-z0-9.-]*\s*=\s*[^,]+)*\Z")
ATTRIBUTE = re.compile(r"[A-Za-z][A-Za-z0-9.;-]{0,99}\Z")
# A scope as OAuth has it: anything printable but a space, a quote and a backslash.
SCOPE = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+\Z")


class Provider:
    """A provider as its row has it (the columns in the order listed() and one() read them), the JSON read. sealed: its
    secrets as they are kept (encrypted); secret(db, name) gives one in clear, for the connection that needs it."""

    def __init__(self, row):
        (self.id, self.kind, self.name, self.position, off, doors, settings, sealed, make, rules, self.made_at, self.changed_at,
         self.ok_at, self.fail_at, self.fail_why, failed, self.key) = tuple(row)
        self.fail_values = _json(failed, {})
        self.on = not off
        # Added and never switched on: not finished, where one that was on and is off now was switched off by the owner.
        self.never_on = off == NEVER_ON
        self.doors = [d for d in DOORS if d in _json(doors, [])]
        # A setting that a later release adds has its default in a row kept before it.
        self.settings = {**presets.of_kind(self.kind), **_json(settings, {})}
        self.sealed = _json(sealed, {})
        self.make_accounts = bool(make)
        self.rules = {**presets.RULES, **_json(rules, {})}
        # How many accounts the change that this is the answer of took off its people.
        self.unlinked = 0

    @property
    def preset(self):
        """The preset's id, for the mark on its tile and its button."""
        return self.settings.get("preset") or self.kind

    def secret(self, db, name, settings=None):
        """The secret name in clear, to be sent where its settings say (settings: others it is tried with). Raises SignInError
        secret_missing, secret_unreadable or no_library."""
        return secrets.open_sealed(db, self.id, name, self.sealed.get(name), sent_to(self.kind, settings or self.settings, name))

    def secret_or_empty(self, db, name, settings=None):
        """The secret name in clear, "" where none was typed (a client without a secret, an unnamed reader of a directory)."""
        return self.secret(db, name, settings) if self.sealed.get(name) else ""

    def state_of(self, db, name):
        """What a page says of the secret name (secrets.state())."""
        return secrets.state(db, self.id, name, self.sealed.get(name), sent_to(self.kind, self.settings, name))

    def needs(self):
        """The secrets it cannot work without: a directory's service account has a password."""
        return ("bind_password",) if self.kind == "ldap" and self.settings.get("bind_dn") else ()

    def problem(self, db):
        """Why it can sign nobody in as it stands, before it is asked anything: "secret_unreadable" (restored from another
        server, or with another address: its secrets are typed again), "secret_missing", "no_library", or ""."""
        if not library(self.kind):
            return "no_library"
        states = [self.state_of(db, name) for name in SECRETS[self.kind]]
        if "unreadable" in states:
            return "secret_unreadable"
        if any(not self.sealed.get(name) for name in self.needs()):
            return "secret_missing"
        return ""

    def public(self, db):
        """Everything of it a page or the API shows: no secret, only whether each is there."""
        return {"id": self.id, "key": self.key, "kind": self.kind, "preset": self.preset, "name": self.name, "position": self.position,
                "on": self.on, "never_on": self.never_on, "doors": list(self.doors), "settings": dict(self.settings),
                "secrets": {name: self.state_of(db, name) for name in SECRETS[self.kind]},
                "make_accounts": self.make_accounts, "rules": self.rules, "made_at": self.made_at,
                "changed_at": self.changed_at, "ok_at": self.ok_at, "fail_at": self.fail_at, "fail_why": self.fail_why or "",
                "fail_values": self.fail_values,
                "problem": self.problem(db)}


def _json(text, default):
    """A column's JSON, or default for a text that is none or of another type (a row written by hand)."""
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _text(value):
    """A value as its column keeps it: JSON in one form, so that two equal values are the same text."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def library(kind):
    """Whether the libraries a kind needs are installed: PyJWT for an OpenID Connect provider, ldap3 for a directory, and
    cryptography for both (their tokens' signatures, the secrets kept)."""
    try:
        import cryptography  # noqa: F401
        if kind == "oidc":
            import jwt  # noqa: F401
        else:
            import ldap3  # noqa: F401
    except ImportError:
        return False
    return True


# ------------------------------------------------------------------------------------------------ reading

def listed(db):
    """Every provider, in the order the owner set (the order they are tried and shown in)."""
    return [Provider(row) for row in
            db.rows("SELECT id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, made_at, changed_at, "
                    "ok_at, fail_at, fail_why, fail_values, callback FROM IdentityProvider ORDER BY position, id")]


def one(db, provider_id):
    """The provider of an id, or None."""
    row = db.row("SELECT id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, made_at, changed_at, "
                 "ok_at, fail_at, fail_why, fail_values, callback FROM IdentityProvider WHERE id = ?", (str(provider_id),))
    return Provider(row) if row is not None else None


def serving(db, door, kind=None):
    """The providers that sign people in at door now (switched on, serving it), in order; of one kind with kind. What a
    sign-in form shows buttons of (kind "oidc": id, preset and name are all it needs) and which directories a typed password
    goes to (kind "ldap")."""
    return [p for p in listed(db) if p.on and door in p.doors and kind in (None, p.kind)]


# ------------------------------------------------------------------------------------------------ the checks

def private_host(host):
    """Whether a host is of a home's or an office's own network: this computer, a private address, a name with no dot (a
    container's, a PC's) or one of the names kept for such networks. An issuer there may be without encryption, as a server
    on the same network is; one on the internet may not."""
    host = (host or "").lower().strip("[]")
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback or address.is_link_local
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".localhost", ".local", ".lan", ".internal", ".home.arpa")))


def _plain(text, most=TEXT_MAX):
    """Why a text of one line cannot be kept, or ""."""
    if not isinstance(text, str):
        return "wrong_type"
    if len(text) > most:
        return "too_long"
    # Control characters, line ends and the marks that turn a line's direction around: none belongs in a name or an address.
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs") for c in text):
        return "bad_characters"
    return ""


def _issuer_of(settings):
    """An issuer to compare: a slash at its end is no other one."""
    return str(settings["issuer"]).rstrip("/")


def _ldap_places(settings):
    """Where a directory's addresses lead: {(host, port)}."""
    out = set()
    for url in settings["urls"] if isinstance(settings["urls"], list) else []:
        if not _ldap_url(url):
            at = urllib.parse.urlsplit(url)
            out.add((at.hostname, at.port or (636 if at.scheme == "ldaps" else 389)))
    return out


# The secret of each kind that is sent to the service itself. (A client certificate's key is sent nowhere.)
SENT = {"oidc": "client_secret", "ldap": "bind_password"}


def sent_to(kind, settings, name):
    """The places a secret is sent to with these settings, as texts: a client's secret goes where the issuer's document says, a
    service account's password to the directory's addresses. Every address as a connection takes it, of a row written by hand
    too: one that nobody can have typed is a place of its own."""
    if SENT[kind] != name:
        return set()
    if kind == "oidc":
        return {_issuer_of(settings)}
    out = set()
    for url in settings["urls"] if isinstance(settings["urls"], list) else [settings["urls"]]:
        try:
            host, port, _ = address_of(url)
            out.add(f"{host}:{port}")
        except (ValueError, TypeError, AttributeError):
            out.add(str(url))
    return out


def good_for(kind, settings, name):
    """The places a secret typed with these settings may be sent to from then on: those, and the other usual port of the same
    directory, as LDAPS and StartTLS are two ways to it."""
    places = sent_to(kind, settings, name)
    return places if kind == "oidc" else places | {f"{place.rpartition(':')[0]}:{port}" for place in places for port in (389, 636)}


def moved_secret(kind, old, new):
    """The secret that new settings would send to another place than old ones did, "" for none."""
    name = SENT[kind]
    # (A service account that is taken away takes its password with it: _fitting().)
    return name if (kind == "oidc" or new["bind_dn"]) and sent_to(kind, new, name) - good_for(kind, old, name) else ""


def _fitting(kind, settings, sealed):
    """The secrets that go with settings: a directory that is read without an account has no password for one. Kept, it would
    go along to whatever address is set next, and to whoever is there once an account is named again."""
    return {k: v for k, v in sealed.items() if k != "bind_password" or kind != "ldap" or settings["bind_dn"]}


def other_service(kind, old, new):
    """Whether new settings may be another service's, whose people only look like the ones of old: another issuer; another
    directory's tree, or another directory where none is named; another attribute for the lasting id. Their lasting ids are
    compared letter for letter, and at another service the same one may be someone else."""
    if kind == "oidc":
        return _issuer_of(old) != _issuer_of(new)
    return _other_id(old, new) or _other_directory(old, new)


def _other_directory(old, new):
    """Whether a directory's settings may lead to another one."""
    # The tree is a place's end: dc=example,dc=com of ou=people,dc=example,dc=com, or its last part where it has no dc.
    parts = [re.sub(r"\s*([,=])\s*", r"\1", s["base"]).casefold().split(",") for s in (old, new)]
    trees = [[p for p in names if p.startswith("dc=")] or names[-1:] for names in parts]
    if all(s["base"] for s in (old, new)):
        return trees[0] != trees[1]
    return not {host for host, _ in _ldap_places(old)} & {host for host, _ in _ldap_places(new)}


def _other_id(old, new):
    """Whether a directory's people are told apart by another attribute than they were."""
    return old["attr_id"].lower() != new["attr_id"].lower()


def same_service(kind, one, other):
    """Whether two settings lead to one service, where a person is the same person: the same client of the same issuer (some give
    a person another lasting id at each client); one directory by an address that both have and the tree their people are in, whichever attribute tells them apart."""
    if kind == "oidc":
        return bool(one["issuer"]) and _issuer_of(one) == _issuer_of(other) and one["client_id"] == other["client_id"]
    hosts = [{host for host, _ in _ldap_places(settings)} for settings in (one, other)]
    return bool(hosts[0] & hosts[1]) and not _other_directory(one, other)


def _issuer(value):
    """Why an issuer cannot be kept, or ""."""
    if not value:
        return "missing"
    try:
        at = urllib.parse.urlsplit(value)
        host, _ = at.hostname, at.port
    except ValueError:
        return "not_address"
    # An issuer is compared letter for letter and has no query: an address with one is a page's, not an issuer's.
    if at.scheme not in ("http", "https") or not host or at.query or at.fragment or at.username or re.search(r"\s", value):
        return "not_address"
    return "not_https" if at.scheme == "http" and not private_host(host) else ""


def _ldap_url(value):
    """Why a directory's address cannot be kept, or ""."""
    if not isinstance(value, str):
        return "wrong_type"
    try:
        at = urllib.parse.urlsplit(value)
        host, _ = at.hostname, at.port
    except ValueError:
        return "not_address"
    good = at.scheme in ("ldap", "ldaps") and host and at.path in ("", "/") and not (at.query or at.fragment or at.username)
    return "" if good and not re.search(r"\s", value) else "not_address"


def _filter(value, marks):
    """Why a directory's filter cannot be kept, or ""; marks: the places it may name, the first of which it must (one of
    them for a group's filter)."""
    if not value:
        return "missing"
    depth = 0
    for i, c in enumerate(value):
        depth += (c == "(") - (c == ")")
        # Closed before it was opened, or closed whole with more behind it: two filters, which a directory reads as none.
        if depth < 0 or (depth == 0 and i < len(value) - 1):
            return "not_filter"
    if depth or not value.startswith("(") or "=" not in value:
        return "not_filter"
    named = set(re.findall(r"\{([^{}]*)\}", value))
    if not named & set(marks):
        return "no_login_mark"
    return "" if named <= set(marks) else "unknown"


def _check_oidc(settings):
    """What of an OpenID Connect provider's settings cannot be kept, by the setting's name."""
    bad = {"issuer": _issuer(settings["issuer"]), "client_id": "" if settings["client_id"] else "missing"}
    scopes = settings["scopes"].split()
    bad["scopes"] = ("bad_characters" if not all(SCOPE.match(s) for s in scopes) else "" if "openid" in scopes else "no_openid")
    for name in ("claim_login", "claim_groups"):
        bad[name] = "bad_characters" if re.search(r"\s", settings[name]) else ""
    bad["sign_out_there"] = "" if isinstance(settings["sign_out_there"], bool) else "wrong_type"
    return bad


def _check_ldap(settings):
    """What of a directory's settings cannot be kept, by the setting's name."""
    urls = settings["urls"]
    bad = {"urls": "wrong_type" if not isinstance(urls, list) else "missing" if not urls else "too_many" if len(urls) > 5
           else next((w for w in map(_ldap_url, urls) if w), "")}
    for name in ("base", "groups_base"):
        # "" is where the directory itself says its people are, and where people are.
        bad[name] = "not_dn" if settings[name] and not DN.match(settings[name]) else ""
    bad["filter"] = _filter(settings["filter"], ("login",))
    bad["groups_filter"] = _filter(settings["groups_filter"], ("dn", "login"))
    bad["groups"] = "" if settings["groups"] in GROUP_LOOKUPS else "unknown"
    for name in ("attr_id", "attr_login", "attr_name", "attr_mail"):
        # The lasting id and the login are what a person is told apart by; a name and an address may be nowhere.
        need = name in ("attr_id", "attr_login")
        bad[name] = ("missing" if need else "") if not settings[name] else "" if ATTRIBUTE.match(settings[name]) else "bad_characters"
    # (A yes is a number to Python.)
    bad["tries"] = "" if type(settings["tries"]) is int and 1 <= settings["tries"] <= TRIES_MOST else "not_tries"
    return bad


def check_settings(kind, settings):
    """What of a kind's whole settings cannot be kept: {"issuer": "not_https"...}, {} when all can."""
    known = presets.of_kind(kind)
    bad = {}
    for name, value in settings.items():
        if name not in known:
            bad[name] = "unknown"
        elif isinstance(known[name], str) and name not in ("ca", "client_cert"):
            # A text of one line; the certificates are checked as certificates below.
            bad[name] = _plain(value)
    if any(bad.values()):
        return {k: v for k, v in bad.items() if v}
    chosen = presets.preset(settings["preset"])
    bad = _check_oidc(settings) if kind == "oidc" else _check_ldap(settings)
    bad["preset"] = "" if chosen is not None and chosen["kind"] == kind else "unknown"
    for name in ("ca", "client_cert"):
        bad[name] = ("wrong_type" if not isinstance(settings[name], str)
                     else certs.problem(settings[name], "cert") if settings[name] else "")
    return {k: v for k, v in bad.items() if v}


def check_rules(rules):
    """What of the rules cannot be kept: {"default": "unknown", "rules.0.role": "unknown"...}, {} when all can. A rule is
    {"group": name, "role": role} or {"claim": name, "has": value, "role": role}; a role one of ROLES."""
    if not isinstance(rules, dict) or not isinstance(rules.get("rules", []), list):
        return {"rules": "wrong_type"}
    bad = {k: "unknown" for k in rules if k not in ("rules", "default")}
    if rules.get("default", "player") not in ("player", "refuse"):
        bad["default"] = "unknown"
    entries = rules.get("rules", [])
    if len(entries) > RULES_MAX:
        bad["rules"] = "too_many"
        return bad
    for i, rule in enumerate(entries):
        at = f"rules.{i}"
        if not isinstance(rule, dict) or set(rule) not in ({"group", "role"}, {"claim", "has", "role"}):
            bad[at] = "wrong_type"
            continue
        if rule["role"] not in ROLES:
            bad[f"{at}.role"] = "unknown"
        for name in set(rule) - {"role"}:
            why = _plain(rule[name], 400)
            if why or not rule[name].strip():
                bad[f"{at}.{name}"] = why or "missing"
    return bad


def check_fields(kind, fields, old=None, names=()):
    """What of a provider's fields cannot be kept, by the field's name as the page and the API name it ("name",
    "settings.issuer", "secrets.client_key", "rules.rules.0.role"): {} when all can. fields: as the module says, what is left
    out taken from old (the Provider being changed) or the defaults. names: the other providers' names. A sheet's step gives
    what it has and looks at its own fields in the answer; add() and change() look at all of them."""
    bad = {}
    whole = whole_fields(kind, fields, old)
    for name in fields:
        if name not in ("kind", "name", "doors", "settings", "secrets", "make_accounts", "rules", "on") \
                and name != ("key" if old is None else "links"):
            bad[name] = "unknown"
    if old is None and kind == "oidc" and fields.get("key") and not (isinstance(fields["key"], str) and KEY.match(fields["key"])):
        bad["key"] = "unknown"
    if old is not None and fields.get("links") not in (None, "keep", "drop"):
        bad["links"] = "unknown"
    name = whole["name"]
    bad["name"] = _plain(name, NAME_MAX) or ("missing" if not name.strip() else "")
    if not bad["name"] and name.strip().casefold() in {str(n).casefold() for n in names}:
        # Two buttons of one name could not be told apart.
        bad["name"] = "taken"
    doors = whole["doors"]
    bad["doors"] = ("wrong_type" if not isinstance(doors, list) else "missing" if not doors
                    else "unknown" if any(d not in DOORS for d in doors) else "")
    for flag in ("make_accounts", "on"):
        bad[flag] = "" if isinstance(whole[flag], bool) else "wrong_type"
    if not isinstance(fields.get("settings", {}), dict):
        bad["settings"] = "wrong_type"
    else:
        bad.update({f"settings.{k}": v for k, v in check_settings(kind, whole["settings"]).items()})
    bad.update({f"rules.{k}": v for k, v in check_rules(whole["rules"]).items()})
    typed = fields.get("secrets", {})
    if not isinstance(typed, dict):
        bad["secrets"] = "wrong_type"
    else:
        for key, value in typed.items():
            bad[f"secrets.{key}"] = ("unknown" if key not in SECRETS[kind] else "wrong_type" if not isinstance(value, str)
                                     else "" if key == "client_key" else "too_long" if len(value) > TEXT_MAX
                                     else "bad_characters" if re.search(r"[\x00-\x1f\x7f]", value) else "")
        _check_kept(kind, whole, typed, old, bad)
    # Of a provider being changed, only what is changed: a certificate's file that went missing meanwhile keeps nobody from
    # giving the provider another name.
    return {k: v for k, v in bad.items() if v and (old is None or _named(k, fields))}


def _named(at, fields):
    """Whether the field at (as check_fields names it) is among fields; a secret's always is (it is looked at with the
    settings that need it)."""
    first, _, rest = at.partition(".")
    if first == "secrets":
        return True
    return first in fields and (first != "settings" or rest in fields["settings"] or not rest)


def _check_kept(kind, whole, typed, old, bad):
    """What the secrets and the settings come to together, put into bad: a service account has a password, a client
    certificate its key."""
    def has(name):
        """Whether the provider has the secret name once this is kept."""
        return bool(typed[name]) if name in typed else bool(old is not None and old.sealed.get(name))

    settings = whole["settings"]
    moved = moved_secret(kind, old.settings, settings) if old is not None and not bad.get("settings.issuer") and not bad.get("settings.urls") else ""
    if moved and old.sealed.get(moved) and moved not in typed:
        # Else whoever may change a provider could read a secret that no page shows: by having it sent to them.
        bad["secrets." + moved] = "secret_again"
    if kind == "ldap" and settings.get("bind_dn") and not has("bind_password"):
        # A directory takes a name with an empty password for an unnamed reader, and says it signed in.
        bad["secrets.bind_password"] = "needs_password"
    if typed.get("client_key") and not bad.get("secrets.client_key"):
        bad["secrets.client_key"] = certs.problem(typed["client_key"], "key")
    cert = settings.get("client_cert")
    if not cert or bad.get("settings.client_cert") or bad.get("secrets.client_key"):
        return
    if old is not None and cert == old.settings.get("client_cert") and "client_key" not in typed:
        # The pair that was kept, as it was.
        return
    if typed.get("client_key"):
        # Both at hand: they must be one pair. (A kept key with a new certificate is looked at by change(), which can open it.)
        why = certs.pair_problem(cert, typed["client_key"], typed.get("client_key_password", ""))
        bad["secrets.client_key"] = "" if why == "key_password" else why
        bad["secrets.client_key_password"] = why if why == "key_password" else ""
    elif not has("client_key") and not certs.KEY.search(certs.text_of(cert) if not certs.problem(cert, "cert") else ""):
        # A PEM that holds both needs no key beside it.
        bad["secrets.client_key"] = "missing"


def whole_fields(kind, fields, old=None):
    """A provider's fields whole: what fields says, the rest old's (a Provider) or the defaults of a new one. Its settings and
    rules are laid over the old ones name by name; its secrets are what was typed alone."""
    if old is not None:
        base = {"name": old.name, "doors": list(old.doors), "settings": dict(old.settings), "make_accounts": old.make_accounts,
                "rules": dict(old.rules), "on": old.on}
    else:
        base = {"name": "", "doors": list(DOORS), "settings": presets.of_kind(kind), "make_accounts": True,
                "rules": dict(presets.RULES), "on": False}
    out = {k: fields.get(k, v) for k, v in base.items() if k not in ("settings", "rules")}
    out["name"] = out["name"].strip() if isinstance(out["name"], str) else out["name"]
    for key in ("settings", "rules"):
        given = fields.get(key, {})
        out[key] = {**base[key], **given} if isinstance(given, dict) else given if key == "rules" else base[key]
    # Each door once, in the order every page shows them.
    if isinstance(out["doors"], list) and all(d in DOORS for d in out["doors"]):
        out["doors"] = [d for d in DOORS if d in out["doors"]]
    return out


# ------------------------------------------------------------------------------------------------ the changes

def _refuse(bad):
    """BadFields for a bad that names a field."""
    if bad:
        raise BadFields(bad)


def _group_places(db, kind, fields, old=None):
    """The places of the groups a directory's rules name without one: {the name: its place}, for what is kept. A name alone could
    be another group's later, made by whoever may make groups somewhere in the directory. {} where the directory does not
    answer now: it is asked at each sign-in then. Raises BadFields for a name no group or several have, with their places."""
    rules = whole_fields(kind, fields, old)["rules"].get("rules") or []
    at = {n: rule["group"] for n, rule in enumerate(rules) if "group" in rule and not mapping.is_place(rule["group"])}
    if kind != "ldap" or not at or not library(kind) or (old is not None and not {"rules", "settings", "secrets"} & set(fields)):
        return {}
    from . import ldap, trial
    found, bad, choices = {}, {}, {}
    try:
        with ldap.Directory(trial.Tried(kind, fields, old), db, reach.within(PLACES_SECONDS)) as directory:
            for n, name in at.items():
                try:
                    found[name] = directory.group_place(name)
                except SignInError as e:
                    if e.why not in ("group_unknown", "group_twice"):
                        raise
                    bad[f"rules.rules.{n}.group"], choices[f"rules.rules.{n}.group"] = e.why, e.values.get("places", "").split("; ")
    except SignInError:
        # Not one that answers as it is set: its test says why, and its rules stand as they are written.
        return {}
    if bad:
        raise BadFields(bad, {k: v for k, v in choices.items() if v != [""]})
    return found


def look(db, kind, fields, old=None):
    """Whether fields can be kept, what they name in a directory too: nothing is. Raises BadFields as add() and change() do."""
    _refuse(check_fields(kind, fields, old))
    _group_places(db, kind, fields, old)


def _placed(rules, places):
    """Rules with a place for each name that has one (_group_places)."""
    return {**rules, "rules": [{**rule, "group": places.get(rule["group"], rule["group"])} if "group" in rule else rule
                               for rule in rules.get("rules") or []]}


def _by_another_id(db, old, fields):
    """The linked people's lasting ids by the attribute fields names, {the one they are kept by: the new one}, where the owner
    says that they are the same people: they go on signing in to their accounts. Who is in the directory no more is not among
    them, nor are two whom it gives one id. None where that attribute stays. Raises what stops the look, and no_subject where the
    directory shows it of none of them."""
    now = whole_fields(old.kind, fields, old)["settings"]
    if old.kind != "ldap" or fields.get("links") != "keep" or not _other_id(old.settings, now):
        return None
    from . import ldap, trial
    kept = [row[0] for row in db.rows("SELECT subject FROM IdentityLink WHERE provider = ?", (old.id,))]
    found = {}
    if kept:
        with ldap.Directory(trial.Tried(old.kind, fields, old), db, reach.within(PEOPLE_SECONDS)) as directory:
            found = {subject: directory.subject_of(old.settings["attr_id"], subject) for subject in kept}
        times = collections.Counter(found.values())
        found = {subject: new for subject, new in found.items() if new and times[new] == 1}
        if not found:
            raise SignInError("no_subject", attribute=now["attr_id"])
    return found


def _link_by(tx, provider_id, people):
    """The links of a provider's people by the ids in people (_by_another_id), inside a change's transaction. Gives how many were
    taken away: the old id of someone who was not found is kept by nobody, as it may be another person's by the new attribute."""
    kept = [row[0] for row in tx.rows("SELECT subject FROM IdentityLink WHERE provider = ?", (provider_id,))]
    gone = [subject for subject in kept if subject not in people]
    tx.executemany("DELETE FROM IdentityLink WHERE provider = ? AND subject = ?", [(provider_id, subject) for subject in gone])
    # By way of ids that nobody has: one person's new number may be another one's old.
    way = randoms.token_hex(16)
    moves = [(subject, f"{way}-{n}", people[subject]) for n, subject in enumerate(kept) if subject in people]
    for steps in ([(new, provider_id, old) for old, new, _ in moves], [(new, provider_id, old) for _, old, new in moves]):
        tx.executemany("UPDATE IdentityLink SET subject = ? WHERE provider = ? AND subject = ?", steps)
    return len(gone)


def _sealed(db, provider_id, typed, kind, settings):
    """The secrets that were typed (clear texts by name), sealed for the provider and the addresses in its settings."""
    return {name: secrets.seal(db, provider_id, name, text, good_for(kind, settings, name)) for name, text in typed.items() if text}


def free_key(db, preset, taken=None):
    """The end of a new provider's return address: its preset's name, a second one's with a number (keycloak, keycloak-2). Free
    again once a provider is removed, so that one added again has the address that is registered there."""
    taken = {p.key for p in listed(db)} if taken is None else taken
    return next(key for key in (preset if n == 1 else f"{preset}-{n}" for n in range(1, MOST + 2)) if key not in taken)


def add(db, fields):
    """A provider added, last in the order and switched off unless fields["on"]: the Provider as kept. Raises BadFields for
    fields that cannot be kept (every one at once) and SignInError no_library where its secrets cannot be encrypted."""
    kind = fields.get("kind")
    if kind not in KINDS:
        raise BadFields({"kind": "missing" if not kind else "unknown"})
    _refuse(check_fields(kind, fields))
    whole = whole_fields(kind, fields)
    whole["rules"] = _placed(whole["rules"], _group_places(db, kind, fields))
    provider_id = randoms.token_hex(8)
    # Sealed before the transaction: the key's first look may write (its row made), which waits for no guard then.
    sealed = _fitting(kind, whole["settings"], _sealed(db, provider_id, fields.get("secrets", {}), kind, whole["settings"]))
    now = int(time.time())

    def work(tx):
        """The name still free and the place last, under the providers' guard."""
        others = listed(tx)
        if len(others) >= MOST:
            raise BadFields({"kind": "too_many"})
        if whole["name"].casefold() in {p.name.casefold() for p in others}:
            raise BadFields({"name": "taken"})
        key = "" if kind != "oidc" else fields.get("key") or free_key(tx, whole["settings"]["preset"])
        if key and key in {p.key for p in others}:
            raise BadFields({"key": "taken"})
        tx.execute("INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, "
                   "made_at, changed_at, callback) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (provider_id, kind, whole["name"], max((p.position for p in others), default=0) + 1,
                    0 if whole["on"] else NEVER_ON, _text(whole["doors"]), _text(whole["settings"]), _text(sealed),
                    int(whole["make_accounts"]), _text(whole["rules"]), now, now, key))

    db.write(GUARD, work)
    return one(db, provider_id)


def change(db, provider_id, fields):
    """A provider's fields changed, what fields leaves out as it was: the Provider as kept, with how many links went (unlinked).
    Raises SignInError provider_gone, LinksAsked where it becomes another service and fields does not say what its people's links
    are, and what add() raises."""
    old = one(db, provider_id)
    if old is None:
        raise SignInError("provider_gone")
    if fields.get("kind", old.kind) != old.kind:
        # Another kind has other settings, and other people: it is another provider.
        raise BadFields({"kind": "unknown"})
    _refuse(check_fields(old.kind, fields, old))
    typed = fields.get("secrets", {})
    new_cert = (fields.get("settings") or {}).get("client_cert")
    if new_cert and not typed.get("client_key") and old.sealed.get("client_key"):
        # A new certificate for the kept key (a renewal signed for the same key), looked at where the key opens.
        password = typed.get("client_key_password", None)
        why = certs.pair_problem(new_cert, old.secret(db, "client_key"),
                                 old.secret_or_empty(db, "client_key_password") if password is None else password)
        _refuse({"secrets.client_key": why} if why else {})
    seen = whole_fields(old.kind, fields, old)["settings"]
    new, places, people = _sealed(db, provider_id, typed, old.kind, seen), _group_places(db, old.kind, fields, old), _by_another_id(db, old, fields)
    now = int(time.time())

    def work(tx):
        """The row as it is now with the fields laid over it, so that a change made since the first look (another door
        switched, another secret typed on another page) stays."""
        here = one(tx, provider_id)
        if here is None:
            raise SignInError("provider_gone")
        whole = whole_fields(here.kind, fields, here)
        whole["rules"] = _placed(whole["rules"], places)
        if whole["name"].casefold() in {p.name.casefold() for p in listed(tx) if p.id != provider_id}:
            raise BadFields({"name": "taken"})
        sent = SENT[here.kind]
        # Typed here, or on another page since the first look: in either case for the address there was then.
        if (typed[sent] if sent in typed else here.sealed.get(sent)) \
                and moved_secret(here.kind, seen if sent in typed else here.settings, whole["settings"]):
            raise BadFields({"secrets." + sent: "secret_again"})
        unlinked = 0
        if other_service(here.kind, here.settings, whole["settings"]):
            linked = int(tx.value("SELECT COUNT(*) FROM IdentityLink WHERE provider = ?", (here.id,), 0) or 0)
            other_id = here.kind == "ldap" and _other_id(here.settings, whole["settings"])
            # (Or they were looked up by what another page has changed since.)
            if linked and (fields.get("links") not in ("keep", "drop")
                           or fields["links"] == "keep" and other_id and (people is None or _other_id(here.settings, old.settings))):
                raise LinksAsked(linked)
            if fields.get("links") == "keep" and other_id:
                unlinked = _link_by(tx, here.id, people or {})
            if fields.get("links") != "keep":
                tx.execute("DELETE FROM IdentityLink WHERE provider = ?", (here.id,))
                unlinked = tx.changes()
                # Nobody has told the other service this server's return address yet.
                if here.kind == "oidc" and "return_url" not in fields.get("settings", {}):
                    whole["settings"]["return_url"] = ""
            # What was begun at the service it was is answered there.
            tx.execute("DELETE FROM SignInFlow WHERE provider = ?", (here.id,))
        sealed = _fitting(here.kind, whole["settings"], {k: v for k, v in {**here.sealed, **new}.items() if typed.get(k, v)})
        tx.execute("UPDATE IdentityProvider SET name = ?, off = ?, doors = ?, settings = ?, secrets = ?, make_accounts = ?, "
                   "rules = ?, changed_at = ? WHERE id = ?",
                   (whole["name"], 0 if whole["on"] else NEVER_ON if here.never_on else 1, _text(whole["doors"]), _text(whole["settings"]), _text(sealed),
                    int(whole["make_accounts"]), _text(whole["rules"]), now, provider_id))
        return unlinked

    unlinked = db.write(GUARD, work)
    # Asked as a new one: what it did before the change says nothing of it now.
    reach.forget(provider_id)
    kept = one(db, provider_id)
    if kept is not None:
        kept.unlinked = unlinked
    return kept


def turn(db, provider_id, on):
    """A provider switched on or off: the Provider as kept. Off signs nobody in and asks it nothing; its people's accounts,
    their links and the sessions they have stay. Nothing else of it is looked at: a provider that is set wrong can always be
    switched off. Raises SignInError provider_gone."""
    if on:
        db.execute("UPDATE IdentityProvider SET off = 0, changed_at = ? WHERE id = ?", (int(time.time()), str(provider_id)))
    else:
        # One that never was on stays what it is.
        db.execute("UPDATE IdentityProvider SET off = CASE WHEN off = 2 THEN 2 ELSE 1 END, changed_at = ? WHERE id = ?",
                   (int(time.time()), str(provider_id)))
    reach.forget(provider_id)
    here = one(db, provider_id)
    if here is None:
        raise SignInError("provider_gone")
    return here


def order(db, ids):
    """The providers put in the order of ids; one that ids does not name comes after them, in the order it was. Returns every
    id in its new order. Raises SignInError provider_gone for an id that is none's."""
    wanted = [str(i) for i in ids]

    def work(tx):
        """Every row's place written again, under the providers' guard."""
        have = [p.id for p in listed(tx)]
        if set(wanted) - set(have):
            raise SignInError("provider_gone")
        new = list(dict.fromkeys(wanted)) + [i for i in have if i not in wanted]
        tx.executemany("UPDATE IdentityProvider SET position = ? WHERE id = ?", [(n, i) for n, i in enumerate(new, 1)])
        return new

    return db.write(GUARD, work)


def remove(db, provider_id):
    """A provider removed with its secrets, its links, its sign-ins under way and the record of them, in one transaction; the
    accounts stay, with the passwords they have (one the provider made has none until it is given one). Returns how many
    accounts were linked to it. Raises SignInError provider_gone."""
    def work(tx):
        """Every row of the provider's, or none."""
        tx.execute("DELETE FROM IdentityProvider WHERE id = ?", (str(provider_id),))
        if tx.changes() != 1:
            raise SignInError("provider_gone")
        tx.execute("DELETE FROM IdentityLink WHERE provider = ?", (str(provider_id),))
        linked = tx.changes()
        tx.execute("DELETE FROM SignInFlow WHERE provider = ?", (str(provider_id),))
        tx.execute("DELETE FROM SignInEvent WHERE provider = ?", (str(provider_id),))
        return linked

    return db.write(GUARD, work)


# ------------------------------------------------------------------------------------------------ the return address

def note_return(db, provider_id, url):
    """The return address an OpenID Connect provider knows this server by: noted when it is put to use, when a sign-in came back
    through it, and when a test found that it knows it."""
    here = one(db, provider_id)
    if here is None or here.kind != "oidc" or here.settings["return_url"] == url:
        # Nothing to write: every sign-in asks, and the address changes once in a long while.
        return

    def work(tx):
        """That one setting of the row as it is now; nothing else of it is looked at or changed."""
        row = one(tx, provider_id)
        if row is not None:
            tx.execute("UPDATE IdentityProvider SET settings = ? WHERE id = ?",
                       (_text({**row.settings, "return_url": url}), str(provider_id)))

    db.write(GUARD, work)


def return_state(provider, now):
    """What is known of a provider's return address, now being this server's for it (handoff.return_url() of the address it is
    reached at now and the provider's key): {"now", "registered": the one it knows, as far as this server can tell, "moved": this
    server's is another one, or the provider's last test found that it does not know it, "fits": False where the provider takes no
    such address}. One that never was on has registered "", and moved is False."""
    settings = provider.settings if isinstance(provider, Provider) else provider
    chosen = presets.preset(settings.get("preset")) or {}
    at = urllib.parse.urlsplit(now)
    # https, or this computer's own name where the provider asks for https elsewhere.
    fits = not chosen.get("https_return") or at.scheme == "https" or at.hostname == "localhost"
    registered = settings.get("return_url") or ""
    refused = isinstance(provider, Provider) and provider.fail_why == "return_refused" and provider.fail_values.get("return_url") == now
    return {"now": now, "registered": registered, "moved": refused or (bool(registered) and registered != now), "fits": fits}
