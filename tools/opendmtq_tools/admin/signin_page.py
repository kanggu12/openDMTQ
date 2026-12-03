"""The Sign-in page: what people sign in with, a tile each (this server's own accounts first, then every sign-in service in
its order), each service's details and last sign-ins, and the steps that add one or change it (templates/signin.html and
signin_sheets.html). And what the sign-in pages show of the services: the buttons and the directories' line.

Everything here is a view: plain values made from a service's row as the sign-in module keeps it (signin/), read by the
templates. PRESETS is what this server knows of each kind of service before a word is typed: which of its answers it needs,
what its own screens call them, and which return addresses it takes."""

import datetime
import string
import time

from flask import render_template, request, session
from markupsafe import Markup, escape

from .. import strings
from ..signin import events as record
from ..signin import links as kept_links
from ..signin import owner, presets, providers
from . import core, signin_forms, signin_work
from .core import DB_ERRORS, ago, app, BASE, db, t

# The services a person can choose, in the order the cards have them. kind: oidc (people sign in on the service's own
# page) or ldap (with their directory's ID and password, on this server's form). mark: the letters of its mark, drawn in the
# pages' own face (no service's logo). asks: the answers its address needs, each a field of the step "Address". anyone: its
# accounts are the whole world's, so that new people are not let in unless the owner says so. where: the title of the step that
# asks them. register: the line that names the field of its own screens the return address goes into; at: the one that says
# where in them the client's ID and secret are, or which account a directory is read with. host, filter and attrs: a directory's
# examples of its address and of a filter, and the attributes with a person's ID and with what never changes of them.
PRESETS = (
    {"key": "keycloak", "kind": "oidc", "name": "Keycloak", "mark": "K", "asks": ("address", "realm"),
     "where": "sso.where_realm", "register": "sso.reg_keycloak", "at": "sso.at_keycloak", "example": "https://auth.example.com"},
    {"key": "entra", "kind": "oidc", "name": "Microsoft Entra ID", "mark": "E", "asks": ("tenant",),
     "where": "sso.where_tenant", "register": "sso.reg_entra", "at": "sso.at_entra", "example": "00000000-0000-0000-0000-000000000000"},
    {"key": "google", "kind": "oidc", "name": "Google", "mark": "G", "asks": (), "anyone": True,
     "where": "sso.where_google", "register": "sso.reg_google", "at": "sso.at_google", "example": ""},
    {"key": "authentik", "kind": "oidc", "name": "Authentik", "mark": "A", "asks": ("address", "application"),
     "where": "sso.where_application", "register": "sso.reg_authentik", "at": "sso.at_authentik", "example": "https://auth.example.com"},
    {"key": "adfs", "kind": "oidc", "name": "AD FS", "mark": "FS", "asks": ("address",),
     "where": "sso.where_title", "register": "sso.reg_adfs", "at": "sso.at_adfs", "example": "https://adfs.corp.example"},
    {"key": "okta", "kind": "oidc", "name": "Okta", "mark": "O", "asks": ("address",),
     "where": "sso.where_title", "register": "sso.reg_okta", "at": "sso.at_okta", "example": "https://company.okta.com"},
    {"key": "oidc", "kind": "oidc", "name": "sso.pick_oidc", "mark": "ID", "asks": ("issuer",),
     "where": "sso.where_issuer", "register": "sso.reg_oidc", "at": "sso.at_oidc", "example": "https://auth.example.com"},
    {"key": "ad", "kind": "ldap", "name": "Active Directory", "mark": "AD", "host": "dc1.corp.example", "account": "dmtq@corp.example",
     "filter": "(sAMAccountName={login})", "at": "sso.at_ad",
     "attrs": ("sAMAccountName", "objectGUID")},
    {"key": "openldap", "kind": "ldap", "name": "OpenLDAP", "mark": "OL", "host": "ldap.corp.example",
     "account": "cn=dmtq,ou=services,dc=corp,dc=example", "at": "sso.at_ldap", "filter": "(uid={login})", "attrs": ("uid", "entryUUID")},
    {"key": "freeipa", "kind": "ldap", "name": "FreeIPA", "mark": "IPA", "host": "ipa.corp.example", "at": "sso.at_freeipa",
     "account": "uid=dmtq,cn=sysaccounts,cn=etc,dc=corp,dc=example", "filter": "(uid={login})", "attrs": ("uid", "ipaUniqueID")},
    {"key": "389ds", "kind": "ldap", "name": "389 Directory Server", "mark": "389", "host": "ldap.corp.example", "at": "sso.at_ldap",
     "account": "uid=dmtq,ou=services,dc=corp,dc=example", "filter": "(uid={login})", "attrs": ("uid", "nsUniqueId")},
    {"key": "ldap", "kind": "ldap", "name": "sso.pick_ldap", "mark": "", "host": "ldap.corp.example",
     "account": "cn=dmtq,dc=corp,dc=example", "at": "sso.at_ldap",
     "filter": "(uid={login})", "attrs": ("uid", "entryUUID")},
)
BY_KEY = {p["key"]: p for p in PRESETS}

# The answers of the step "Address", by their name: their label's key (the service's name in it), their longest value, and
# whether they are an address.
ASKS = {"address": ("sso.f_address", 300, True), "realm": ("sso.f_realm", 100, False), "tenant": ("sso.f_tenant", 100, False),
        "application": ("sso.f_slug", 100, False), "issuer": ("sso.f_issuer", 300, True)}

# What stands in front of an answer in its service's addresses, and what stands there that is none (addresses that Authentik's
# applications share): an address copied whole has both answers in it.
PARTS = {"realm": ("/realms/",), "application": ("/application/o/", *presets.SHARED)}

# Where people sign in, in the one order every screen has them: their words and their mark (the sprite of signin.html).
DOORS = (("site", "sso.door_site", "window"), ("launcher", "sso.door_launcher", "screen"), ("admin", "sso.door_admin", "shield"))

# The lamp of what came of a sign-in: what the service or this server did not bring to its end is red, what a person was
# refused for is neither.
LAMPS = {"ok": "on", "wrong": "off", "off": "off", "not_allowed": "off", "down": "bad", "refused": "bad"}
# The last sign-ins a service's details have: how many people, and among how many sign-ins they are looked for.
PEOPLE_SHOWN, AMONG = 10, 300

# The lines of a test as its list shows them: the steps of each line (what a connection goes through is one line, as a person
# asks one thing of it), and the steps that are asked for only where a person was given to try.
CHECK_LINES = {"oidc": (("reach",), ("tls",), ("document", "keys"), ("client",), ("return",)),
               "ldap": (("reach",), ("tls",), ("bind",), ("base",), ("person",), ("rights",))}
ASKED_FOR = ("person", "rights")
# How many of a person's groups are named; the rest is a number. (A person of a company's directory can be in hundreds.)
GROUPS_NAMED = 5


def service_name(preset):
    """A preset's name on its card: a product's own name, or the words of the two that are any other."""
    return t(preset["name"]) if preset["name"].startswith("sso.") else preset["name"]


def button_name(preset):
    """The name a new service starts with on the sign-in pages: the product's own, or the kind's for any other."""
    return {"oidc": "OpenID Connect", "ldap": "LDAP"}.get(preset["key"], preset["name"])


FIT_WORDS = {"https": "sso.fit_https", "domain": "sso.fit_domain", "both": "sso.fit_both"}


def soft(value):
    """A value of a line as text of the page. An address is broken over two lines after a slash of its path alone: its
    scheme and host stay whole, on the next line where they do not fit on this one."""
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        return escape(value)
    scheme, _, rest = value.partition("://")
    host, *path = rest.split("/")
    return (Markup('<span class="origin">{}://{}{}</span>').format(scheme, host, "/" if path else "")
            + Markup("/<wbr>").join(escape(part) for part in path))


def filled(key, values):
    """A shared line (strings_signin.py) with its values, "" for one that is not known: never a name in braces."""
    return t(key, **{**{name: "" for _, name, _, _ in string.Formatter().parse(strings.STRINGS["en"][key]) if name},
                     **{name: soft(value) if isinstance(value, str) else value for name, value in values.items()}})


def why_words(why, values):
    """A reason in the owner's words: its name (the sign-in module's, errors.WHYS) and what is known of it. "" for none."""
    if not why:
        return ""
    key = f"sso.why_{why}"
    return filled(key, values) if key in strings.STRINGS["en"] else filled("sso.why_other", {"detail": why})


def has_line(key):
    """Whether there is such a line (a reason that has nothing to add has none)."""
    return key in strings.STRINGS["en"]


def sentence(words, names=()):
    """A reason as a line of its own: with a capital, unless it begins with a name or an address, which stay as they are."""
    text = str(words)
    as_is = text.startswith('<span class="origin">') or any(n and text.startswith(str(soft(n))) for n in names)
    return Markup(text if as_is else text[:1].upper() + text[1:])


def said(outcome, why, name, who="", account="", minutes=""):
    """What a person at a sign-in page is told of a sign-in that did not go through: the words of their own sign-in's reason
    (the sign-in module's errors.PERSONS), else the outcome's, which say nothing of the service's setup."""
    key = f"sso.person_{why}"
    return filled(key if key in strings.STRINGS["en"] else f"sso.out_{outcome}", {"name": name, "who": who, "account": account, "minutes": minutes})


def check_lines(kind, answer):
    """A test's answer (the sign-in module's: {"steps": [{"key", "state", "why", "values"}], "found"}) as the list shows it:
    [{"key", "state", "label", "note", "certs", "put"}], put being the step that puts right what it stopped at. A line stops where
    its first step does and says why and what makes it pass; a step that is asked for only with a person to try stays out until
    one was."""
    by = {s["key"]: s for s in answer["steps"]}
    person = (answer.get("found") or {}).get("person")
    out = []
    for keys in CHECK_LINES[kind]:
        label = t(f"sso.step_{keys[0]}")
        mine = [by[k] for k in keys if k in by]
        if not mine or (keys[0] in ASKED_FOR and mine[0]["state"] == "skip"):
            continue
        stopped = next((s for s in mine if s["state"] == "bad"), None)
        asks = next((s for s in mine if s["state"] == "ask"), None)
        if stopped:
            values = stopped["values"]
            if keys[0] == "person" and values.get("login"):
                # The ID that was typed, which is what is wrong.
                label = values["login"]
            note = sentence(why_words(stopped["why"], values), values.values())
            fix = f"sso.fix_{stopped['why']}"
            put, certs = owner.put_right(stopped["why"], kind), stopped["why"] in owner.CERT_WHYS
            # Where the list offers the certificates' step itself, its words are the offer.
            if fix in strings.STRINGS["en"] and not certs:
                note = note + Markup("<br>") + filled(fix, values)
        else:
            # What each found, in one line.
            facts = [filled(f"sso.fact_{s['values']['fact']}", {k: v for k, v in s["values"].items() if k != "fact"})
                     for s in mine if s["state"] in ("ok", "ask") and s["values"].get("fact")]
            note, certs, put = Markup(", ").join(facts), False, ""
            if keys[0] == "person" and person:
                # Who was found, and the groups that the next step's question is about.
                label, who = person["login"], person["name"] or person["login"]
                note = t("sso.try_groups", who=who, groups=groups_named(person["groups"])) if person["groups"] else t("sso.try_no_groups", who=who)
        out.append({"key": keys[0], "state": "bad" if stopped else asks["state"] if asks else mine[-1]["state"], "label": label,
                    "note": note, "certs": certs, "put": put})
    return out


def groups_named(groups):
    """A person's groups in one line, a directory's by their names: the first few, and how many more there are."""
    few = ", ".join(map(owner.called, groups[:GROUPS_NAMED]))
    return t("sso.groups_more", groups=few, n=len(groups) - GROUPS_NAMED) if len(groups) > GROUPS_NAMED else few


def doors(keys):
    """The places a service signs people in at, as the chips name them."""
    return [{"key": key, "words": t(words), "mark": mark} for key, words, mark in DOORS if key in (keys or ())]


def rules_of(row):
    """Who may sign in with a service, as the steps ask it (signin/owner.py): {"who", "groups", "domain", "admin_groups"}."""
    return owner.rules_of(row.get("rules"), row.get("make_accounts", True))


def who_words(row):
    """Who may sign in with a service, in one line: everyone, the groups or the domain named, or the linked accounts."""
    r = rules_of(row)
    if r["who"] == "groups":
        return t("sso.who_groups_short", groups=", ".join(map(owner.called, r["groups"])))
    if r["who"] == "domain":
        return t("sso.who_domain_short", domain=r["domain"])
    if r["who"] == "linked":
        return t("sso.who_linked_short")
    return t("sso.who_all_google") if row.get("preset") == "google" else t("sso.who_all")


def state(row):
    """A service's state (owner.STATES) as its tile shows it: its lamp, its word, what the tile says, and the one thing its
    button does (finish, change, on, try, test, secret, put: changed at the step that puts it right)."""
    ldap, key, words = row["kind"] == "ldap", owner.state_of(row), t(owner.state_words(row))
    if key == "unfinished":
        # The steps that add it were closed before their end.
        return {"key": "unfinished", "lamp": "wait", "words": words, "sum": t("sso.sum_unfinished"), "go": "finish"}
    if key == "off":
        return {"key": "off", "lamp": "off", "words": words, "sum": t("sso.sum_off"), "go": "on"}
    if key == "secret":
        return {"key": "secret", "lamp": "wait", "words": words, "go": "secret", "sum": t("sso.sum_password") if ldap else t("sso.sum_secret")}
    if key == "cannot":
        # A part of this server the kind needs is not installed.
        return {"key": "cannot", "lamp": "bad", "words": words, "go": "test",
                "sum": stop_words(row["problem"], {"library": "ldap3" if ldap else "PyJWT"})}
    if key == "address":
        # What puts it right is done at the service, with the address the tile has: the button tries it.
        return {"key": "address", "lamp": "wait", "words": words, "go": "try",
                "sum": t("sso.sum_unregistered") if owner.unregistered(row) else t("sso.sum_address")}
    if key == "down":
        # What the owner can put right is one press away, at its step; a service that does not answer is asked again.
        step = owner.put_right(row.get("fail_why"), row["kind"])
        return {"key": "down", "lamp": "bad", "words": words, "go": "put" if step else "test", "step": step,
                "sum": stop_words(row.get("fail_why"), {**owner.known(row), **(row.get("fail_values") or {})}),
                "since": t("sso.since", ago=ago(row["fail_at"]))}
    # In use: its button changes it; a service with a page of its own that nobody came back from yet is tried first (only then
    # is it known for certain that it sends people back here).
    came = row.get("ok_at") or any(e["outcome"] == "ok" for e in row.get("events") or [])
    return {"key": "on", "lamp": "on", "words": words, "go": "change" if ldap or came else "try",
            "sum": t("sso.sum_ldap", host=owner.host_of(row)) if ldap else t("sso.sum_oidc", host=owner.host_of(row))}


def stop_words(why, values):
    """What stops a service, as its tile's sentence: with its full stop, but after an address or a name at its end."""
    text = sentence(why_words(why, values), values.values())
    return text if any(v and text.endswith(str(soft(v))) for v in values.values()) else text + "."


def event(e):
    """One of a service's last sign-ins: when, who, where, and what came of it with its lamp."""
    who, why = e.get("who") or "", e.get("why") or ""
    # Somebody's change of mind and their many tries are no trouble of the service's.
    lamp = "off" if why == "cancelled" or why in record.NOT_ASKED else LAMPS.get(e["outcome"], "bad")
    door = owner.OWNERS.get(e.get("door"), ("",))[0]
    # Its reason under it, but for those the outcome says whole.
    told = why != "cancelled" and e["outcome"] in ("refused", "down", "not_allowed", "off")
    return {"ago": ago(e["at"]), "at": datetime.datetime.fromtimestamp(e["at"]).strftime("%Y-%m-%d %H:%M"), "who": who,
            "door": t(door) if door else next((d["words"] for d in doors([e.get("door")])), ""), "words": t(owner.came(e)), "lamp": lamp,
            "why": sentence(why_words(why, {"login": who, **(e.get("values") or {})}), (who,)) if told else "", "times": e.get("times", 1)}


def by_person(events):
    """What came of each person's sign-ins among a service's last ones, each once, the newest first, with how often it did (times): one
    person's many wrong passwords hide nobody else. The owner's own trials and links are apart from them."""
    newest = {}
    for e in events:
        # What is said of it is what makes it the same: a wrong password and a wrong ID are one.
        same = ((e.get("who") or "").casefold(), e.get("door") in owner.OWNERS, owner.came(e), "" if e["outcome"] == "wrong" else e.get("why"))
        newest.setdefault(same, {**e, "times": 0})["times"] += 1
    return list(newest.values())[:PEOPLE_SHOWN]


def service(row, first=False, last=False):
    """A service's row (the sign-in module's public() with its return address' state and its last sign-ins) as its tile, its
    details and its change read it. first, last: its place among those of its kind: the buttons of the sign-in pages, or the
    directories, which are asked one after the other."""
    # settings.py is imported once the API's table is there, as lifecycle.py does it.
    from . import settings
    preset = BY_KEY.get(row.get("preset")) or BY_KEY[row["kind"]]
    s, rules = row["settings"], rules_of(row)
    ldap = row["kind"] == "ldap"
    # The details' facts, in the order a person checks them: what it is, where, its account, who.
    facts = [(t("sso.row_kind"), t("sso.kind_ldap" if ldap else "sso.kind_oidc", name=service_name(preset)), False)]
    if ldap:
        facts += [(t("db.field_host"), owner.address_of(row), True),
                  (t("db.field_tls"), "LDAPS" if (s.get("urls") or [""])[0].startswith("ldaps:") else "StartTLS", False),
                  (t("sso.account"), s.get("bind_dn", ""), True), (t("sso.base"), s.get("base") or t("sso.base_auto"), bool(s.get("base")))]
    else:
        facts += [(t("sso.f_issuer"), s.get("issuer", ""), True), (t("sso.client_id"), s.get("client_id", ""), True)]
    # The steps ask a preset's own answers, or the issuer whole where it was set so (the API, the command line).
    asks = preset if ldap or not preset.get("asks") or row.get("answers") else BY_KEY["oidc"]
    facts += [(t("sso.row_who"), who_words(row), False),
              (t("sso.row_admins"), t("sso.admins_group", group=", ".join(map(owner.called, rules["admin_groups"]))) if rules["admin_groups"] else t("sso.admins_accounts"), False)]
    # Where a directory's groups are, small under their names.
    places = {t("sso.row_who"): owner.places(rules["groups"] if rules["who"] == "groups" else ()), t("sso.row_admins"): owner.places(rules["admin_groups"])}
    # The certificates of the owner's own, each with its subject, its end and its fingerprint.
    certs = [(t(words), settings.cert_line(s[name])) for name, words in (("ca", "set.row_ca"), ("client_cert", "db.field_cert")) if s.get(name)]
    return {"id": row["id"], "kind": row["kind"], "name": row["name"], "preset": preset, "mark": preset["mark"],
            "state": state(row), "doors": doors(row.get("doors")), "facts": [(*fact, places.get(fact[0], ())) for fact in facts], "certs": certs,
            # (Nobody can have signed in with one that was never on: where it is then.)
            "last": t("sso.last", ago=ago(row["ok_at"])) if row.get("ok_at") else owner.host_of(row) if row.get("never_on") else t("sso.last_none"),
            "return_url": (row.get("returns") or {}).get("now", ""), "events": [event(e) for e in by_person(row.get("events") or [])],
            "on": bool(row.get("on")), "linked": row.get("linked", 0), "first": first, "last_place": last, "order": t("sso.move_title_ldap" if ldap else "sso.move_title"), "asks": asks["key"], "form": signin_forms.values(row)}


def new_values():
    """What the steps that add a service start with: the defaults a service without groups or rules works with."""
    return {"port": 636, "tls": "ldaps", "who": "all", "doors": list(owner.NEW_DOORS)}


def choices(addresses, names=()):
    """The presets as the cards and the steps read them: the words of their names and fields, the return address a new one has
    (addresses, signin_work.new_addresses()) and whether the service takes it, and the name it starts with beside the ones
    there are (names)."""
    taken, out = {n.casefold() for n in names}, []
    for p in PRESETS:
        end, back = addresses.get(p["key"], ("", ""))
        why = owner.fits(p["key"], back) if back else None
        out.append({"key": p["key"], "end": end, "back": back, "kind": p["kind"], "name": service_name(p), "button": owner.free_name(button_name(p), taken), "mark": p["mark"],
                    "fields": [field(p, name) for name in p.get("asks", ())], "register": t(p["register"]) if p.get("register") else "",
                    "where": t(p["where"], name=p["name"]) if p.get("where") else "", "at": t(p["at"]),
                    "fit": t(FIT_WORDS[why], name=p["name"]) if why else "", "fit_why": why or "",
                    "account": p.get("account", ""), "host": p.get("host", ""), "filter": t("sso.filter_auto", example=p["filter"]) if p.get("filter") else "",
                    "attrs": p.get("attrs", ("", "")), "anyone": bool(p.get("anyone")),
                    # How many wrong passwords of one person a directory is asked with, before the owner says another number.
                    "tries": owner.of_preset(p["key"])["tries"] if p["kind"] == "ldap" else ""})
    return out


def field(preset, name):
    """One answer of the step "Address" for a preset: its name in the form, its label, its example."""
    words, most, is_url = ASKS[name]
    product = preset["name"] if not preset["name"].startswith("sso.") else ""
    # The first answer has the preset's example; a realm's and a slug's say nothing more than their label, and are read from the first
    # one where it was copied whole.
    first = name == preset["asks"][0]
    return {"name": name, "label": t(words, name=product) if "{name}" in strings.STRINGS["en"][words] else t(words), "max": most,
            "url": is_url, "example": preset["example"] if first else "", "parts": " ".join((f"{preset['key']}_{preset['asks'][1]}", *PARTS[preset["asks"][1]]))
            if first and len(preset["asks"]) > 1 else ""}


def local_accounts():
    """How many accounts this server has, and how many of them have admin rights (None for a database that is away)."""
    try:
        with db() as con:
            row = con.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN admin = 1 AND (admin_until IS NULL OR admin_until > ?) THEN 1 ELSE 0 END), 0) "
                              "FROM SiteUser", (int(time.time()),)).fetchone()
            return {"accounts": int(row[0]), "admins": int(row[1])}
    except DB_ERRORS:
        return None


def rows():
    """The sign-in services as the page reads them, in their order."""
    return signin_forms.kept_rows()


def brief():
    """The same with what a sign-in page and the Accounts page show of them alone, by one look at the database. None while it is
    away: a sign-in page is then as one without services, and its form works for the owner."""
    try:
        with db() as con:
            return [{"id": p.id, "kind": p.kind, "name": p.name, "preset": p.preset, "on": p.on, "doors": p.doors} for p in providers.listed(con)]
    except DB_ERRORS:
        return []


def mark_of(row):
    """The letters of a service's mark."""
    return (BY_KEY.get(row.get("preset")) or BY_KEY[row["kind"]])["mark"]


def ways(door, listed=None, now="", other=""):
    """What a sign-in page shows of the services that serve its door: the buttons (each its name, its mark and where it
    begins), and the directories whose ID works in the form. now: the service by name that the page's words send its visitor
    to, whose button stands by those words and not among the others; other: the one that let in somebody who may not sign in
    here, asked for another account by those words (now, with other)."""
    serving = [r for r in (brief() if listed is None else listed) if r.get("on") and door in (r.get("doors") or ())]
    buttons = [{"id": r["id"], "name": r["name"], "mark": mark_of(r)} for r in serving if r["kind"] == "oidc"]
    return {"buttons": [b for b in buttons if b["name"] != now], "now": next(({**b, "other": bool(other)} for b in buttons if b["name"] == (now or other)), None),
            "ldap": ", ".join(r["name"] for r in serving if r["kind"] == "ldap")}


# Why a person a service knows is not signed in here, where another account of theirs at the service may be.
ANOTHER = ("account_off", "no_account", "rules_refuse", "not_admin", "no_free_id", "owners_id", "person_linked", "account_linked")


def lands(state, **values):
    """landing() in both languages, by their code: the page's switch shows the other one."""
    out = {}
    for code in strings.STRINGS:
        with core.acting_as(code, None):
            out[code] = landing(state, **values)
    return out


def landing(state, name="", mark=None, outcome="", why="", who="", account="", to="", other="", form=None, result=None, linking=False, asks=None):
    """The page a browser lands on between a service and this server (templates/signin_land.html), by its state:
        hand      signed in at the service, on the way to the site (to, with the fields its form takes: the one-time sign-in)
        open      a one-time link opened: its key, which is in the address behind the # alone, sent on (to) with form's fields
        refused   a sign-in that did not go through: what its person is told of it (said()), the way back (to), and the one to
                  the service with the question which account (other); of an account's link (linking), its one way on is that (to,
                  form), and without one the link itself is
        tried     what the owner's trial sign-in came to: who it is there and what they are here, or why it stopped, and the trial
                  with another account (other)
        link      an account about to be linked: the button that goes to the service (to, with the link's fields)
        ask       back from there: whom (who) it would link the account to, and the service again for somebody else (other)
        linked    it is linked: a sign-in with the service, where it serves the site (to), or the site
        gone      its link was used, or its time is over
    name, mark: the service's. Returns the template's values: the title, one line, rows of facts, one button (form: the
    fields it posts, None for a plain way on; auto: it is sent by itself), and the one for another account (other, with the fields
    asks, None for a plain way there)."""
    out = {"mark": mark, "tone": "ok", "title": "", "line": "", "fix": "", "rows": [], "to": "", "form": None, "auto": False, "go": "", "after": "",
           "other": other, "asks": asks, "another": t("sso.land_another")}
    if state == "hand":
        out.update(title=t("sso.land_hand"), line=t("sso.land_hand_line", name=name), to=to, form=form, auto=True, go=t("sso.land_go"))
    elif state == "open":
        out.update(title=t("sso.land_open"), to=to, form={**(form or {}), "key": ""}, auto=True, go=t("sso.land_go"))
    elif state == "refused":
        out.update(tone="bad", title=t("sso.land_not_linked" if linking else "sso.land_refused"), line=said(outcome, why, name, who, account), to=to, form=form,
                   go=t("sso.land_another" if linking and why in ANOTHER else "sso.land_again"),
                   after=t("sso.land_link_again") if linking and why == "ran_out" else "")
    elif state == "tried":
        out.update(another=t("sso.land_try_another"), title=t("sso.land_tried" if result["ok"] else "sso.land_tried_not"), tone="ok" if result["ok"] else "bad", after=t("sso.land_close"))
        if not result["ok"]:
            # The owner's own trial: the reason in the owner's words, with what makes it pass.
            values = result.get("values") or {}
            fix = f"sso.fix_{result['why']}"
            out.update(line=sentence(why_words(result["why"], values), values.values()), fix=filled(fix, values) if fix in strings.STRINGS["en"] else "")
        if result.get("who"):
            rights = {"admin": "sso.land_admin", "player": "sso.land_player"}.get(result.get("role"), "sso.land_nowhere")
            out["rows"] = [(name, Markup(" ").join(Markup('<span class="part">{}</span>').format(x) for x in (result["who"], result.get("email")) if x))]
            if result.get("account"):
                out["rows"].append((t("sso.land_id"), t("sso.land_id_new", id=result["account"]) if result.get("new") else result["account"]))
            out["rows"] += [(t("sso.land_groups"), groups_named(result.get("groups") or []) or t("sso.land_groups_none")), (t("sso.land_rights"), t(rights))]
    elif state == "link":
        out.update(tone="link", title=t("sso.land_link"), line=t("sso.land_link_line", account=account, name=name), to=to, form=form, go=t("sso.button", name=name))
    elif state == "ask":
        out.update(tone="link", title=t("sso.land_ask"), rows=[(name, who), (t("sso.land_id"), account)], to=to, form=form, go=t("sso.link_go"))
    elif state == "linked":
        out.update(title=t("sso.land_linked"), line=t("sso.land_linked_line", who=who, account=account, name=name), to=to or "/opendmtq/",
                   go=t("sso.button", name=name) if to else t("sso.land_site"))
    else:
        out.update(mark=None, tone="bad", title=t("sso.land_link_gone"), line=t("sso.land_link_gone_line"), to="/opendmtq/", go=t("sso.land_site"))
    return out


def linkable():
    """The services an account can be linked to on the Accounts page, in their order: what its sheet chooses from."""
    return [{"id": r["id"], "kind": r["kind"], "name": r["name"], "mark": mark_of(r)} for r in brief() if r.get("on")]


def links():
    """Every account's people at the services: {the account's ID in lower case: [{"provider", "name"}]}."""
    try:
        with db() as con:
            return kept_links.by_account(con)
    except DB_ERRORS:
        return {}


def account_links():
    """The same for the Accounts page's rows: {the account's ID in lower case: [{"id", "service", "mark", "who"}]}."""
    by = {r["id"]: r for r in brief()}
    return {account: [{"id": one["provider"], "service": by[one["provider"]]["name"], "who": one["name"], "mark": mark_of(by[one["provider"]])}
                      for one in mine if one["provider"] in by]
            for account, mine in links().items()}


def page_values():
    """Everything the Sign-in page reads; what the last form left for this look at it (signin_forms.py) is taken: a field that was
    not right (wrong), the service the steps that add one have kept on their way (draft), the one whose details are open."""
    listed = rows()
    draft = session.pop("signin_draft", "")
    # The steps that add one have the address of the service they kept on their way, which is registered by now.
    addresses = signin_work.new_addresses([r for r in listed if r["id"] != draft])
    addresses.update({r["preset"]: (r["key"], r["returns"]["now"]) for r in listed if r["id"] == draft and r["kind"] == "oidc"})
    of_kind = {r["id"]: [one["id"] for one in listed if one["kind"] == r["kind"]] for r in listed}
    return {"local": local_accounts(), "services": [service(r, of_kind[r["id"]][0] == r["id"], of_kind[r["id"]][-1] == r["id"]) for r in listed],
            "choices": choices(addresses, [r["name"] for r in listed if r["id"] != draft]), "new": new_values(),
            # (Its address as it was understood, by its fields: a whole one that was pasted is cut to the part that is asked for.)
            "answers": next(({f"{r['preset']}_{k}": v for k, v in r["answers"].items()} for r in listed if r["id"] == draft), {}),
            "draft": draft, "wrong": signin_forms.taken_wrong(), "open": session.pop("signin_open", None) or ["", ""],
            # The check's lines as they wait, before a person is given to try.
            "checks": {kind: [t(f"sso.step_{keys[0]}") for keys in lines if keys[0] not in ASKED_FOR] for kind, lines in CHECK_LINES.items()}, "doors": doors([d[0] for d in DOORS])}


@app.route(BASE + "/signin", methods=["GET", "POST"])
def signin_page():
    """What people sign in with: a tile each, and the steps that add and change one. A step's check comes back in the steps'
    own list (signin_forms.keep_check)."""
    if request.method == "POST":
        return signin_forms.act(request.form)
    return render_template("signin.html", page=page_values(), check=signin_forms.taken_check())
