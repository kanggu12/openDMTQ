"""What the owner says of a sign-in service, in one set of names for the Sign-in page's steps, the API's bodies and the command
line's arguments, and that made into the fields a provider is kept with (providers.py) and back. The three ways add and change
a service with the same functions, so that none can do what another cannot.

The names, every one of them optional in a change:

    preset                                   which service it is (presets.PRESETS), when it is added
    name, doors, on                          as providers.py has them
    address, realm, tenant, application,
    issuer                                   the preset's own first answers; a directory's address may be several, the one after
                                             the other asked where the first does not answer
    client_id, scopes, claim_login, claim_groups, sign_out_there
    bind_dn, base, filter, group_lookup, groups_base, groups_filter, attr_id, attr_login, attr_name, attr_mail
                                             a setting; "" is what its preset has
    ca, client_cert                          a certificate: its text, or its file's path on the server PC; "" for none
    client_secret, bind_password, client_key, client_key_password
                                             a secret; "" takes it away
    who                                      "all", "groups", "domain" (a Google Workspace domain) or "linked"
    groups, domain                           whom of "groups" and "domain": a list, a text
    admin_groups                             the groups that get admin rights: a list
    links                                    for a change that may make it another service while accounts are linked to its
                                             people: "keep" where they are the same people, "drop" where they are others
"""

import re
import time

from . import events, links, presets, providers, trial
from .errors import WHYS, BadFields, SignInError

WHO = ("all", "groups", "domain", "linked")

# What a preset's first step asks, over all of them.
ANSWERS = ("address", "realm", "tenant", "application", "issuer")

# Settings whose name here is another: "groups" are the people's groups to the owner, and how a directory is asked for them to
# the settings.
RENAMED = {"group_lookup": "groups"}

# The settings that are set by their own name (the answers make the others).
SETTINGS = {
    "oidc": ("client_id", "scopes", "claim_login", "claim_groups", "sign_out_there", "ca", "client_cert"),
    "ldap": ("bind_dn", "base", "filter", "group_lookup", "groups_base", "groups_filter", "attr_id", "attr_login", "attr_name",
             "attr_mail", "ca", "client_cert"),
}
PEOPLE = ("who", "groups", "domain", "admin_groups")


def of_preset(preset_id):
    """A preset's settings before anything is typed: its kind's own with what the preset fills in."""
    chosen = presets.preset(preset_id)
    if chosen is None:
        raise BadFields({"preset": "missing" if not preset_id else "unknown"})
    return {**presets.of_kind(chosen["kind"]), **chosen["fills"], "preset": preset_id}


# ------------------------------------------------------------------------------------------------ who signs in

def rules_of(rules, make_accounts):
    """The rules a provider is kept with, as the owner chose them: {"who", "groups", "domain", "admin_groups"}."""
    entries = (rules or {}).get("rules") or []
    groups = [r["group"] for r in entries if r.get("role") == "player" and r.get("group")]
    domain = next((r["has"] for r in entries if r.get("claim") == "hd"), "")
    return {"who": "linked" if not make_accounts else "domain" if domain else "groups" if groups else "all", "groups": groups, "domain": domain,
            "admin_groups": [r["group"] for r in entries if r.get("role") == "admin" and r.get("group")]}


def names_of(value):
    """The groups a person typed, as a list: commas (or line ends) between them, each once."""
    parts = re.split(r"[,\n]", value) if isinstance(value, str) else list(value or ())
    return list(dict.fromkeys(p.strip() for p in parts if isinstance(p, str) and p.strip()))


def people(given, old=None):
    """{"make_accounts", "rules"} of who may sign in as given says it; what it leaves out stays as old has it. A group's admin
    rights come before anything else is asked of the rules (the first that fits a person decides). Raises BadFields."""
    now = {**(rules_of(old.rules, old.make_accounts) if old is not None else rules_of(None, True)),
           **{k: given[k] for k in PEOPLE if given.get(k) is not None}}
    if now["who"] not in WHO:
        raise BadFields({"who": "unknown"})
    groups, admins, domain = names_of(now["groups"]), names_of(now["admin_groups"]), str(now["domain"] or "").strip().lower()
    if now["who"] == "groups" and not groups:
        raise BadFields({"groups": "missing"})
    if now["who"] == "domain" and not domain:
        raise BadFields({"domain": "missing"})
    rules = [{"group": g, "role": "admin"} for g in admins]
    rules += [{"group": g, "role": "player"} for g in groups] if now["who"] == "groups" else []
    rules += [{"claim": "hd", "has": domain, "role": "player"}] if now["who"] == "domain" else []
    return {"make_accounts": now["who"] != "linked",
            "rules": {"rules": rules, "default": "refuse" if now["who"] in ("groups", "domain") else "player"}}


# ------------------------------------------------------------------------------------------------ the fields

def fields(given, old=None):
    """A provider's fields as providers.add() and change() take them, made of what given says; old is the Provider that is
    changed. Raises BadFields with the names given has them by."""
    preset_id = old.preset if old is not None else given.get("preset")
    base = of_preset(preset_id)
    kind = presets.preset(preset_id)["kind"]
    out = {} if old is not None else {"kind": kind, "name": presets.preset(preset_id)["name"]}
    settings = {}
    answers = {k: given[k] for k in ANSWERS if given.get(k) is not None}
    if answers or old is None:
        # The first answers, the ones that were not given again as they are now: the issuer, or the directory's addresses.
        filled = presets.fill(preset_id, {**(presets.answers_of(preset_id, old.settings) if old is not None and "issuer" not in answers else {}), **answers})
        made = "issuer" if kind == "oidc" else "urls"
        settings.update(filled if old is None else {made: filled[made]})
    for name in SETTINGS[kind]:
        if given.get(name) is None:
            continue
        key, value = RENAMED.get(name, name), given[name]
        value = value.strip() if isinstance(value, str) else value
        # An empty one is the preset's own, as a field left empty is.
        settings[key] = base[key] if value == "" else value
    # Named without being one of its kind's: said, not dropped.
    strays = {n: "unknown" for other in SETTINGS.values() for n in other if given.get(n) not in (None, "") and n not in SETTINGS[kind]}
    strays.update({n: "unknown" for other in providers.SECRETS.values() for n in other if given.get(n) and n not in providers.SECRETS[kind]})
    if strays:
        raise BadFields(strays)
    if settings:
        out["settings"] = settings
    typed = {n: given[n] for n in providers.SECRETS[kind] if given.get(n) is not None}
    if typed:
        out["secrets"] = typed
    for name in ("name", "doors", "on", "links"):
        if given.get(name) is not None:
            out[name] = given[name]
    if old is None or any(given.get(k) is not None for k in PEOPLE):
        out.update(people(given, old))
    return out


def named(bad, preset_id=""):
    """The fields of a BadFields by the names the owner has them by: {"issuer": "not_https"} of {"settings.issuer": ...}, the
    preset's own answer where the issuer is made of one."""
    chosen = presets.preset(preset_id) or {"ask": ()}
    back = {v: k for k, v in RENAMED.items()}
    # What an issuer or a directory's addresses were made of.
    first = chosen["ask"][0]["name"] if chosen["ask"] else "issuer"
    out = {}
    for key, why in bad.items():
        part, _, name = key.partition(".")
        if part == "settings":
            name = first if name in ("issuer", "urls") else back.get(name, name)
        elif part == "rules":
            name = "groups"
        elif part != "secrets":
            name = key
        out.setdefault(name or part, why)
    return out


def first_wrong(error, preset_id=""):
    """The first field of a BadFields as a person is told it: (its name here, why)."""
    return next(iter(named(error.fields, preset_id).items()), ("", "wrong_type"))


def given_of(provider):
    """What a provider is set to, in the owner's names: what fields() would take to make the same. No secret is in it."""
    settings = provider.settings
    out = {"preset": provider.preset, **dict.fromkeys(ANSWERS, "")}
    out.update(presets.answers_of(provider.preset, settings))
    if provider.kind == "oidc":
        # Always there: what its tokens must say, whatever it was made of.
        out["issuer"] = settings["issuer"]
    for name in SETTINGS[provider.kind]:
        out[name] = settings[RENAMED.get(name, name)]
    return {**out, "name": provider.name, "doors": list(provider.doors), "on": provider.on, **rules_of(provider.rules, provider.make_accounts)}


# ------------------------------------------------------------------------------------------------ what is done with one

def add(db, given):
    """A service added as given says it, last in the order, switched off unless it says on: the Provider. Raises BadFields
    (its names those of providers.py: named() gives the owner's) and what providers.add() raises."""
    return providers.add(db, fields(given))


def change(db, provider_id, given):
    """A service changed, what given leaves out as it was: the Provider. Raises as add() does, and provider_gone."""
    old = providers.one(db, provider_id)
    if old is None:
        raise SignInError("provider_gone")
    if given.get("preset") not in (None, "", old.preset):
        # Another service has other people: it is another one.
        raise BadFields({"preset": "unknown"})
    return providers.change(db, provider_id, fields(given, old))


def test(db, given, provider_id="", return_url="", login="", password=""):
    """The test of a service as given says it (trial.run()'s answer, with linked: how many accounts a change would have to say
    "links" for), kept or not; provider_id: the one being changed, whose
    settings and secrets stand where given says nothing. The kept service as it is (nothing given) has what came of it on its
    tile: one that answers is no longer said not to."""
    old = providers.one(db, provider_id) if provider_id else None
    if provider_id and old is None:
        raise SignInError("provider_gone")
    made = fields(given, old)
    out = trial.run(db, old.kind if old is not None else made["kind"], made, old, return_url, login, password)
    if old is not None and not made:
        _noted(db, old, out)
    # How many accounts the change asks about: they are linked to people of the service as it was.
    other = old is not None and providers.other_service(old.kind, old.settings, providers.whole_fields(old.kind, made, old)["settings"])
    return {**out, "linked": links.count(db, old.id) if other else 0}


def _noted(db, provider, answer):
    """What a test of a kept provider came to, as its tile's state: its last failure gone, or this one in its place."""
    stopped = next((s for s in answer["steps"] if s["state"] == "bad"), None)
    if stopped is None:
        db.execute("UPDATE IdentityProvider SET fail_at = NULL, fail_why = NULL, fail_values = NULL WHERE id = ?", (provider.id,))
    elif WHYS.get(stopped["why"], ("", ()))[0] == "down":
        # A person who was not found is no failure of the provider's.
        db.execute("UPDATE IdentityProvider SET fail_at = ?, fail_why = ?, fail_values = ? WHERE id = ?",
                   (int(time.time()), stopped["why"], events.kept(stopped["values"]), provider.id))


def move(db, provider_id, by):
    """A service one place earlier (by -1) or later (1) in the order: every id in its new order. Raises provider_gone."""
    ids = [p.id for p in providers.listed(db)]
    if provider_id not in ids:
        raise SignInError("provider_gone")
    at = ids.index(provider_id)
    to = min(max(at + by, 0), len(ids) - 1)
    ids.insert(to, ids.pop(at))
    return providers.order(db, ids)
