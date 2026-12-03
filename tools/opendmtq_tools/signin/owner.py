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
    bind_dn, base, filter, group_lookup, groups_base, groups_filter, attr_id, attr_login, attr_name, attr_mail,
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

import ipaddress
import re
import urllib.parse

from . import events, handoff, ldap, links, mapping, presets, providers, trial
from .errors import WHYS, BadFields, SignInError

WHO = ("all", "groups", "domain", "linked")
# Where a new service signs people in until the owner says otherwise.
NEW_DOORS = ("site", "launcher")

# The return addresses a preset registers, where not every one: "https", only those that start with https; "domain", only those
# with a domain name. Each takes localhost.
TAKES = {"entra": ("https",), "google": ("https", "domain")}

# What a preset's first step asks, over all of them.
ANSWERS = ("address", "realm", "tenant", "application", "issuer")

# Settings whose name here is another: "groups" are the people's groups to the owner, and how a directory is asked for them to
# the settings.
RENAMED = {"group_lookup": "groups"}

# The settings that are set by their own name (the answers make the others).
SETTINGS = {
    "oidc": ("client_id", "scopes", "claim_login", "claim_groups", "sign_out_there", "ca", "client_cert"),
    "ldap": ("bind_dn", "base", "filter", "group_lookup", "groups_base", "groups_filter", "attr_id", "attr_login", "attr_name",
             "attr_mail", "tries", "ca", "client_cert"),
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


# A part of a place in a directory, and the ones such a place ends with: what comes after them is the next group.
PLACE_PART = re.compile(r"([A-Za-z][A-Za-z0-9.-]*)\s*=")
PLACE_ENDS = ("dc", "o", "c")


def names_of(value):
    """The groups a person typed, as a list: commas (or line ends) between them, each once. A place in a directory
    (cn=players,ou=groups,dc=example,dc=com) has commas of its own and is one group."""
    if not isinstance(value, str):
        return list(dict.fromkeys(p.strip() for p in value or () if isinstance(p, str) and p.strip()))
    out, last = [], ""
    # (A comma in a name is written with a backslash in a place.)
    for part in (p.strip() for p in re.split(r"(?<!\\)[,\n]", value)):
        found = PLACE_PART.match(part)
        kind = found.group(1).lower() if found else ""
        if kind and last and not (last in PLACE_ENDS and kind not in PLACE_ENDS):
            out[-1] += "," + part
        elif part:
            out.append(part)
        last = kind
    return list(dict.fromkeys(out))


def called(group):
    """A group's name, as a person reads it: a place in a directory by its first part."""
    return mapping.own_name(group) if mapping.is_place(group) else group


def places(groups):
    """The places in a directory among a rule's groups, beside their names."""
    return [g for g in groups if mapping.is_place(g)]


def people(given, old=None):
    """{"make_accounts", "rules"} of who may sign in as given says it; what it leaves out stays as old has it. A group's admin
    rights come before anything else is asked of the rules (the first that fits a person decides). Raises BadFields."""
    now = {**(rules_of(old.rules, old.make_accounts) if old is not None else rules_of(None, True)),
           **{k: given[k] for k in PEOPLE if given.get(k) is not None}}
    if given.get("who") is None and (given.get("groups") or given.get("domain")):
        # Whose people, with no word of who: theirs.
        now["who"] = "groups" if given.get("groups") else "domain"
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
    if old is None:
        # As the steps start: players first, and no new people from a service where the whole world has accounts.
        # (Groups or a domain with no word of who are whose people they are: people().)
        who = {} if given.get("groups") or given.get("domain") else {"who": "linked" if presets.preset(preset_id)["anyone"] else "all"}
        given = {"doors": list(NEW_DOORS), **who, **{k: v for k, v in given.items() if v is not None}}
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
    strays = {n: "other_kind" for other in SETTINGS.values() for n in other if given.get(n) not in (None, "") and n not in SETTINGS[kind]}
    strays.update({n: "other_kind" for other in providers.SECRETS.values() for n in other if given.get(n) and n not in providers.SECRETS[kind]})
    if strays:
        raise BadFields(strays)
    if settings:
        out["settings"] = settings
    typed = {n: given[n] for n in providers.SECRETS[kind] if given.get(n) is not None}
    if typed:
        out["secrets"] = typed
    for name in ("name", "doors", "on", "links", "key"):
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


def by_list(error, rules):
    """A BadFields of providers.py with a group of the rules said by the owner's list that names it (groups, admin_groups);
    choices: {the list: {the group as it was typed: the places of those of that name, none where there is none}}."""
    bad, choices = {}, {}
    for key, why in error.fields.items():
        at = re.fullmatch(r"rules\.rules\.(\d+)\.group", key)
        rule = rules["rules"][int(at.group(1))] if at and int(at.group(1)) < len(rules["rules"]) else None
        if rule is None:
            bad[key] = why
            continue
        mine = "admin_groups" if rule["role"] == "admin" else "groups"
        bad.setdefault(mine, why)
        choices.setdefault(mine, {})[rule["group"]] = list(error.choices.get(key, ()))
    return BadFields(bad, choices)


def field_words(say, name, why, choices=None):
    """Why a field cannot be kept as it is, in words: say(key, **values) gives a line of the pages'."""
    if why in ("group_unknown", "group_twice"):
        # Which of the groups in the field it is.
        these = [group for group, at in ((choices or {}).get(name) or {}).items() if bool(at) == (why == "group_twice")]
        return say(f"sso.field_{why}", group=", ".join(these))
    # The end of a return address is the only one that is taken by another's address.
    return say("sso.field_key_taken" if (name, why) == ("key", "taken") else f"sso.field_{why}")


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


# ------------------------------------------------------------------------------------------------ what is shown of one

# A service's state, what stops every sign-in before what may: not finished (added, never turned on), off, its secret needs
# typing again, a part of this server it needs is not there, the server's address is another than the one registered there,
# its last sign-in or test found that it does not answer as it should, in use.
STATES = ("unfinished", "off", "secret", "cannot", "address", "down", "on")


def row(db, provider, base, most=5):
    """A kept service as the pages, the API and the command line read it: what it is kept with, its first answers, its return
    address at this server's address (base), how many accounts are linked to it, its last sign-ins. No secret is in it."""
    back = handoff.return_url(base, provider.key) if provider.kind == "oidc" else ""
    return {**provider.public(db), "answers": presets.answers_of(provider.preset, provider.settings), "given": given_of(provider),
            "returns": providers.return_state(provider, back), "linked": links.count(db, provider.id),
            "events": events.listed(db, provider.id, most)}


def new_addresses(base, kept):
    """The return address a new service of each preset would have at this server's address (base), beside the ones there are
    (kept, row()s): {the preset: (the end it would be kept with, the address)}. It is registered there before the service is
    added here."""
    taken = {one["key"] for one in kept}
    keys = {p["id"]: providers.free_key(None, p["id"], taken) for p in presets.PRESETS if p["kind"] == "oidc"}
    return {preset: (key, handoff.return_url(base, key)) for preset, key in keys.items()}


def fits(preset_id, address):
    """Why a service does not register this return address: None where it does, "https", "domain" or "both" (it needs the
    two). Each takes localhost as it is, and an address of the kind it asks for."""
    takes, parts = TAKES.get(preset_id, ()), urllib.parse.urlsplit(address)
    host = parts.hostname or ""
    if host in ("localhost", "127.0.0.1"):
        return None
    try:
        ipaddress.ip_address(host)
        named = False
    except ValueError:
        # A name without a dot is no domain of the internet's (a computer's own name on its network).
        named = "." in host
    https = "https" in takes and parts.scheme != "https"
    domain = "domain" in takes and not named
    return "both" if https and domain else "https" if https else "domain" if domain else None


def moved_addresses(db, base, say):
    """The services that know this server by another return address than the one it has at base (the address it moves to): [{"name",
    "return_url": the one to register there, "says": why it takes none such, "" where it does}]. say(key, **values) gives a line."""
    out = []
    for p in providers.listed(db):
        now = handoff.return_url(base, p.key) if p.kind == "oidc" else ""
        if now and now != p.settings["return_url"]:
            fit = fits(p.preset, now)
            out.append({"name": p.name, "return_url": now, "says": str(say(f"sso.fit_{fit}", name=p.name)) if fit else ""})
    return out


def address_of(row):
    """Where a service is: its issuer, or its directory's addresses without the way they are reached by."""
    s = row["settings"]
    return s.get("issuer") or ", ".join(url.partition("://")[2] for url in s.get("urls") or [])


def host_of(row):
    """The service's host alone, as its tile's sentence names it."""
    s = row["settings"]
    return urllib.parse.urlsplit(s.get("issuer") or (s.get("urls") or [""])[0]).hostname or ""


def known(row):
    """What a service's own settings say of a reason's values: where it is, its client, its account, its places."""
    s = row["settings"]
    return {"address": address_of(row), "host": host_of(row), "client": s.get("client_id", ""), "given": s.get("issuer", ""),
            "account": s.get("bind_dn", ""), "base": s.get("base", ""), "filter": s.get("filter", ""),
            "return_url": (row.get("returns") or {}).get("now", "")}


def state_of(one):
    """A row()'s state, one of STATES."""
    if one.get("never_on"):
        return "unfinished"
    if not one.get("on"):
        return "off"
    if one.get("problem"):
        return "secret" if one["problem"] in ("secret_unreadable", "secret_missing") else "cannot"
    if (one.get("returns") or {}).get("moved"):
        return "address"
    # (An address it refused, which is not this server's any more, is no failure now.)
    return "down" if one.get("fail_at") and one.get("fail_why") != "return_refused" else "on"


# A state's words, which the pages and the command line have from here: the names of their texts.
STATE_WORDS = {"unfinished": "sso.state_unfinished", "off": "sso.state_off", "secret": "sso.state_secret", "cannot": "sso.state_cannot",
               "address": "sso.state_address", "down": "sso.state_down", "on": "sso.state_on"}

# The reasons a certificate of the owner's own can end: a check that stops on one offers the certificates' step.
CERT_WHYS = ("tls_authority", "client_cert_needed", "client_cert_refused", "ca_unreadable", "client_cert_unreadable")
# The step of the owner's own that puts right what a service was stopped by; return: the step of its address, for the redirect
# address there, to register at the service. What is in no line here is the service's own to put right, or nobody's: it is
# asked again.
PUT_RIGHT = {"certs": CERT_WHYS, "client": ("client_wrong",), "account": ("bind_wrong", "bind_needed", "base_unknown", "base_empty", "filter_bad"),
             "where": ("bad_address", "name_unknown", "tls_name", "tls_none", "not_ldap", "not_oidc", "issuer_differs", "issuer_shared"),
             "return": ("return_refused", "sign_out_refused")}


def put_right(why, kind):
    """The step (its page's name) that puts right what stopped a service of a kind; "" for none."""
    step = next((step for step, whys in PUT_RIGHT.items() if why in whys), "")
    return "where_ldap" if step == "where" and kind == "ldap" else step


def unregistered(one):
    """Whether the service of a row() was found not to know this server's redirect address, which may be the one it always had."""
    return one.get("fail_why") == "return_refused" and (one.get("fail_values") or {}).get("return_url") == (one.get("returns") or {}).get("now")


def state_words(one):
    """The name of the words a row()'s state is called by. A directory has a password where the others have a secret; one that
    answers, and not as it should, is told from one that does not; an address nobody registered from one that changed."""
    state = state_of(one)
    if state == "secret" and one["kind"] == "ldap":
        return "sso.state_password"
    if state == "down" and put_right(one.get("fail_why"), one["kind"]):
        return "sso.state_stopped"
    return "sso.state_unregistered" if state == "address" and unregistered(one) else STATE_WORDS[state]


# What came of a sign-in (the record's outcomes), and of the owner's own trials and links, where nobody signs in: their doors'
# words, and their own for what came of them.
CAME = {"ok": "sso.came_ok", "wrong": "sso.came_wrong", "off": "sso.came_off", "not_allowed": "sso.came_not_allowed", "down": "sso.came_down",
        "refused": "sso.came_refused"}
OWNERS = {"test": ("sso.door_test", {"ok": "sso.came_can", "not_allowed": "sso.came_cannot"}), "link": ("sso.door_link", {"ok": "sso.came_linked"})}


def came(event):
    """The name of the words for what came of one of a service's last sign-ins."""
    if event.get("why") == "cancelled":
        # Their own choice, and no fault of anyone's.
        return "sso.came_cancelled"
    if event.get("why") in events.NOT_ASKED:
        # Nobody looked at that password: it may have been right.
        return "sso.came_not_asked"
    if event["outcome"] == "down" and put_right(event.get("why"), ""):
        # It answered, and this server could not go on with it: as its tile says it.
        return "sso.came_stopped"
    own = OWNERS.get(event.get("door"), ("", {}))[1]
    return own.get(event["outcome"]) or CAME.get(event["outcome"], "sso.came_refused")


def shown(one):
    """A row() as the API and the command line answer it: the settings by the names they are given in."""
    oidc = one["kind"] == "oidc"
    returns = one["returns"] if oidc else {}
    return {"id": one["id"], "name": one["name"], "preset": one["preset"], "kind": one["kind"], "state": state_of(one), "on": one["on"],
            "doors": one["doors"], "settings": {k: v for k, v in one["given"].items() if k not in ("preset", "name", "doors", "on")},
            # Never a secret itself, only whether there is one.
            "secrets": one["secrets"], "return_url": returns.get("now"), "registered_url": returns.get("registered") or None,
            "linked": one["linked"], "ok_at": one["ok_at"], "fail_at": one["fail_at"], "fail_why": one["fail_why"] or None, "fail_values": one["fail_values"],
            "signins": [{k: e[k] for k in ("at", "door", "who", "account", "outcome", "why", "values")} for e in one["events"]]}


# ------------------------------------------------------------------------------------------------ what is done with one

def free_name(name, taken):
    """A name for a new service that no other has (taken, in lower case): its own, or with a number after it."""
    return next(n for n in (name, *(f"{name} {i}" for i in range(2, 100))) if n.casefold() not in taken)


def add(db, given, base=""):
    """A service added as given says it, last in the order, switched off unless it says on: the Provider. base: this server's
    address. Raises BadFields (its names those of providers.py: named() gives the owner's) and what providers.add() raises."""
    made = fields(given)
    if not given.get("name"):
        # The service's own name, where no other has it.
        made["name"] = free_name(made["name"], {p.name.casefold() for p in providers.listed(db)})
    try:
        return _registered(db, providers.add(db, made), base)
    except BadFields as e:
        raise by_list(e, made["rules"]) from e


def _registered(db, provider, base):
    """A service put to use: this server's return address of the moment is the one registered there, which its owner was shown for
    that, so that another address of the server's is known to be another. The Provider."""
    if provider.kind != "oidc" or not provider.on or not base or provider.settings["return_url"]:
        return provider
    providers.note_return(db, provider.id, handoff.return_url(base, provider.key))
    return providers.one(db, provider.id) or provider


def turn(db, provider_id, on, base=""):
    """A service turned on or off: the Provider. base: this server's address. Raises provider_gone."""
    return _registered(db, providers.turn(db, provider_id, on), base)


def change(db, provider_id, given, base=""):
    """A service changed, what given leaves out as it was: the Provider, with how many accounts are linked to it no more (unlinked).
    Raises as add() does, and provider_gone."""
    old = providers.one(db, provider_id)
    if old is None:
        raise SignInError("provider_gone")
    if given.get("preset") not in (None, "", old.preset):
        # Another service has other people: it is another one.
        raise BadFields({"preset": "unknown"})
    made = fields(given, old)
    try:
        kept = providers.change(db, provider_id, made)
        new = _registered(db, kept, base)
    except BadFields as e:
        raise by_list(e, made.get("rules") or old.rules) from e
    if new.fail_at and (made.get("settings") or made.get("secrets")):
        # It is asked another way from now on: what stopped the old one says nothing of it.
        events.answers(db, provider_id)
        new = providers.one(db, provider_id) or new
    new.unlinked = kept.unlinked
    return new


def test(db, given, provider_id="", base="", login="", password=""):
    """The test of a service as given says it (trial.run()'s answer, with linked: how many accounts a change would have to say
    "links" for), kept or not, at this server's address (base); provider_id: the one being changed, whose settings and secrets
    stand where given says nothing. The kept service as it is (nothing given) has what came of it on its tile: one that answers
    is no longer said not to."""
    old = providers.one(db, provider_id) if provider_id else None
    if provider_id and old is None:
        raise SignInError("provider_gone")
    made = fields(given, old)
    kind = old.kind if old is not None else made["kind"]
    # Its own return address, or the one it will have.
    key = old.key if old is not None else given.get("key") or (providers.free_key(db, given["preset"]) if kind == "oidc" else "")
    out = trial.run(db, kind, made, old, handoff.return_url(base, key) if kind == "oidc" else "", login, password)
    if old is not None and not made:
        _noted(db, old, out)
    # How many accounts the change asks about: they are linked to people of the service as it was.
    other = old is not None and providers.other_service(old.kind, old.settings, providers.whole_fields(old.kind, made, old)["settings"])
    return {**out, "linked": links.count(db, old.id) if other else 0}


def look(db, given, provider_id=""):
    """Whether a service could be kept as given says it, the groups of a directory looked for there: nothing is kept. Raises as
    add() and change() do."""
    old = providers.one(db, provider_id) if provider_id else None
    if provider_id and old is None:
        raise SignInError("provider_gone")
    made = fields(given, old)
    try:
        providers.look(db, old.kind if old is not None else made["kind"], made, old)
    except BadFields as e:
        raise by_list(e, made.get("rules") or old.rules) from e


def _noted(db, provider, answer):
    """What a test of a kept provider came to, as its tile's state: its failure gone, or this one in its place; and its return
    address, where it was found to know it or not."""
    stopped = next((s for s in answer["steps"] if s["state"] == "bad"), None)
    returned = next((s["values"] for s in answer["steps"] if s["values"].get("fact") == "return"), None)
    if returned is not None:
        providers.note_return(db, provider.id, returned["return_url"])
    if stopped is not None and (stopped["why"] == "return_refused" or WHYS.get(stopped["why"], ("", ()))[0] == "down"):
        events.fails(db, provider.id, stopped["why"], events.kept(stopped["values"]))
    else:
        # (A person who was not found is no failure of the provider's.)
        events.answers(db, provider.id, but=() if stopped is None else events.AFTER_THEM)


def move(db, provider_id, by):
    """A service one place earlier (by -1) or later (1) among those of its kind, as a sign-in page has the buttons of the one and asks
    the directories in the order of the other: every id in its new order. Raises provider_gone."""
    listed = providers.listed(db)
    kind = next((p.kind for p in listed if p.id == provider_id), None)
    if kind is None:
        raise SignInError("provider_gone")
    ids, same = [p.id for p in listed], [p.id for p in listed if p.kind == kind]
    beside = same[min(max(same.index(provider_id) + by, 0), len(same) - 1)]
    to = ids.index(beside)
    ids.remove(provider_id)
    ids.insert(to, provider_id)
    return providers.order(db, ids)


# ------------------------------------------------------------------------------------------------ an account's person there

def look_up(db, provider, login, account=""):
    """A directory's person by their ID there, looked up with no password: (the Person, the account they are linked to or "").
    Raises nobody and the directory's own reasons, and, for an account they are to be linked to, person_linked or
    account_linked where either is linked to another."""
    if not handoff.is_login(login):
        raise SignInError("nobody", login=login)
    one = ldap.find(db, provider, login)
    theirs = links.account_of(db, provider.id, one.subject) or ""
    if account and theirs and theirs.lower() != account.lower():
        raise SignInError("person_linked", login=one.who, account=theirs)
    if account and not theirs:
        free(db, provider.id, account)
    return one, theirs


def free(db, provider_id, account):
    """Refuses an account that has its person at a service already: another is linked once that one is taken off."""
    other = next((one["name"] for one in links.of_account(db, account) if one["provider"] == provider_id), None)
    if other is not None:
        raise SignInError("account_linked", login=other, account=account)


def link(db, provider, account, login, base, owners_id, lang=""):
    """An account linked to a person of a service. A directory's is the person of login, linked at once: {"person": their name};
    at a service with a page of its own only the person can say who they are: {"url", "expires"}, a one-time address for them.
    owners_id: the ID of the owner's own account, which is linked to nobody. lang: the language the address's page is in for a
    browser that has none chosen here."""
    if provider.kind == "ldap":
        one, _ = look_up(db, provider, login, account)
        links.link(db, provider.id, one.subject, account, one.who, owner=owners_id)
        return {"person": one.who}
    free(db, provider.id, account)
    made = handoff.open_once(db, base, "link", provider.id, account, lang)
    return {"url": made["url"], "expires": made["expires"]}
