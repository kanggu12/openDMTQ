"""The Sign-in page: what people sign in with, a tile each (this server's own accounts first, then every sign-in service in
its order), each service's details and last sign-ins, and the steps that add one or change it (templates/signin.html and
signin_sheets.html). And what the sign-in pages show of the services: the buttons and the directories' line.

Everything here is a view: plain values made from a service's row as the sign-in module keeps it (signin/), read by the
templates. PRESETS is what this server knows of each kind of service before a word is typed: which of its answers it needs,
what its own screens call them, and which return addresses it takes."""

import datetime
import ipaddress
import string
import time
import urllib.parse

from flask import render_template, session
from markupsafe import Markup, escape

from .. import strings, windows_client
from . import core
from .core import DB_ERRORS, ago, app, BASE, db, t

# The services a person can choose, in the order the cards have them. kind: oidc (people sign in on the service's own
# page) or ldap (with their directory's ID and password, on this server's form). mark: the letters of its mark, drawn in the
# pages' own face (no service's logo). asks: the answers its address needs, each a field of the step "Address". takes: the
# return addresses it registers ("https": only those that start with https; "domain": only those with a domain name;
# localhost is taken by each). anyone: its accounts are the whole world's, so that new people are not let in unless the owner
# says so. register: the line that names the field of its own screens the return address goes into. filter and attrs: a
# directory's example of a filter, and the attributes with a person's ID and with what never changes of them.
PRESETS = (
    {"key": "keycloak", "kind": "oidc", "name": "Keycloak", "mark": "K", "asks": ("address", "realm"), "takes": (),
     "register": "sso.reg_keycloak", "example": "https://auth.example.com"},
    {"key": "entra", "kind": "oidc", "name": "Microsoft Entra ID", "mark": "E", "asks": ("tenant",), "takes": ("https",),
     "register": "sso.reg_entra", "example": "00000000-0000-0000-0000-000000000000"},
    {"key": "google", "kind": "oidc", "name": "Google", "mark": "G", "asks": (), "takes": ("https", "domain"), "anyone": True,
     "register": "sso.reg_google", "example": ""},
    {"key": "authentik", "kind": "oidc", "name": "Authentik", "mark": "A", "asks": ("address", "application"), "takes": (),
     "register": "sso.reg_authentik", "example": "https://auth.example.com"},
    {"key": "adfs", "kind": "oidc", "name": "AD FS", "mark": "FS", "asks": ("address",), "takes": (),
     "register": "sso.reg_adfs", "example": "https://adfs.corp.example"},
    {"key": "okta", "kind": "oidc", "name": "Okta", "mark": "O", "asks": ("address",), "takes": (),
     "register": "sso.reg_okta", "example": "https://company.okta.com"},
    {"key": "oidc", "kind": "oidc", "name": "sso.pick_oidc", "mark": "ID", "asks": ("issuer",), "takes": (),
     "register": "sso.reg_oidc", "example": "https://auth.example.com"},
    {"key": "ad", "kind": "ldap", "name": "Active Directory", "mark": "AD", "account": "dmtq@corp.example",
     "filter": "(sAMAccountName={login})",
     "attrs": ("sAMAccountName", "objectGUID")},
    {"key": "openldap", "kind": "ldap", "name": "OpenLDAP", "mark": "OL", "account": "cn=dmtq,ou=services,dc=corp,dc=example",
     "filter": "(uid={login})", "attrs": ("uid", "entryUUID")},
    {"key": "freeipa", "kind": "ldap", "name": "FreeIPA", "mark": "IPA",
     "account": "uid=dmtq,cn=sysaccounts,cn=etc,dc=corp,dc=example", "filter": "(uid={login})", "attrs": ("uid", "ipaUniqueID")},
    {"key": "389ds", "kind": "ldap", "name": "389 Directory Server", "mark": "389",
     "account": "uid=dmtq,ou=services,dc=corp,dc=example", "filter": "(uid={login})", "attrs": ("uid", "nsUniqueId")},
    {"key": "ldap", "kind": "ldap", "name": "sso.pick_ldap", "mark": "", "account": "cn=dmtq,dc=corp,dc=example",
     "filter": "(uid={login})", "attrs": ("uid", "entryUUID")},
)
BY_KEY = {p["key"]: p for p in PRESETS}

# The answers of the step "Address", by their name: their label's key (the service's name in it), their longest value, and
# whether they are an address.
ASKS = {"address": ("sso.f_address", 300, True), "realm": ("sso.f_realm", 100, False), "tenant": ("sso.f_tenant", 100, False),
        "application": ("sso.f_slug", 100, False), "issuer": ("sso.f_issuer", 300, True)}

# Where people sign in, in the one order every screen has them: their words and their mark (the sprite of signin.html).
DOORS = (("site", "sso.door_site", "window"), ("launcher", "sso.door_launcher", "screen"), ("admin", "sso.door_admin", "shield"))

# What came of a sign-in (the record's outcomes), with its lamp.
OUTCOMES = {"ok": ("sso.came_ok", "on"), "wrong": ("sso.came_wrong", "off"), "off": ("sso.came_off", "off"),
            "not_allowed": ("sso.came_not_allowed", "off"), "down": ("sso.came_down", "bad"), "refused": ("sso.came_refused", "bad")}

# The lines of a test as its list shows them: the steps of each line (what a connection goes through is one line, as a person
# asks one thing of it), and the steps that are asked for only where a person was given to try.
CHECK_LINES = {"oidc": (("reach",), ("tls",), ("document", "keys"), ("client",), ("return",)),
               "ldap": (("reach",), ("tls",), ("bind",), ("base",), ("person",), ("rights",))}
ASKED_FOR = ("person", "rights")
# The reasons a certificate of the owner's own can end: the list then offers the certificates' step.
CERT_WHYS = ("tls_authority", "client_cert_needed", "client_cert_refused", "ca_unreadable", "client_cert_unreadable")


def service_name(preset):
    """A preset's name on its card: a product's own name, or the words of the two that are any other."""
    return t(preset["name"]) if preset["name"].startswith("sso.") else preset["name"]


def button_name(preset):
    """The name a new service starts with on the sign-in pages: the product's own, or the kind's for any other."""
    return {"oidc": "OpenID Connect", "ldap": "LDAP"}.get(preset["key"], preset["name"])


def fits(preset, address):
    """Why a service does not register this return address: None where it does, "https", "domain" or "both" (it needs the
    two). Each takes localhost as it is, and an address of the kind it asks for."""
    parts = urllib.parse.urlsplit(address)
    host = parts.hostname or ""
    if host == "localhost" or host == "127.0.0.1":
        return None
    try:
        ipaddress.ip_address(host)
        named = False
    except ValueError:
        # A name without a dot is no domain of the internet's (a computer's own name on its network).
        named = "." in host
    takes = preset.get("takes") or ()
    https = "https" in takes and parts.scheme != "https"
    domain = "domain" in takes and not named
    return "both" if https and domain else "https" if https else "domain" if domain else None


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


def known(row):
    """What a service's own settings say of a reason's values: where it is, its client, its account, its places."""
    s = row["settings"]
    return {"address": address_of(row), "host": host_of(row), "client": s.get("client_id", ""), "given": s.get("issuer", ""),
            "account": s.get("bind_dn", ""), "base": s.get("base", ""), "filter": s.get("filter", ""),
            "return_url": (row.get("returns") or {}).get("now", "")}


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
    [{"state", "label", "note", "certs"}]. A line stops where its first step does and says why and what makes it pass; a step
    that is asked for only with a person to try stays out until one was."""
    by = {s["key"]: s for s in answer["steps"]}
    person = (answer.get("found") or {}).get("person")
    out = []
    for keys in CHECK_LINES[kind]:
        mine = [by[k] for k in keys if k in by]
        if not mine or (keys[0] in ASKED_FOR and mine[0]["state"] == "skip"):
            continue
        stopped = next((s for s in mine if s["state"] == "bad"), None)
        asks = next((s for s in mine if s["state"] == "ask"), None)
        if stopped:
            values = stopped["values"]
            note = sentence(why_words(stopped["why"], values), values.values())
            fix = f"sso.fix_{stopped['why']}"
            certs = stopped["why"] in CERT_WHYS
            # Where the list offers the certificates' step itself, its words are the offer.
            if fix in strings.STRINGS["en"] and not certs:
                note = note + Markup("<br>") + filled(fix, values)
        else:
            # What each found, in one line.
            facts = [filled(f"sso.fact_{s['values']['fact']}", {k: v for k, v in s["values"].items() if k != "fact"})
                     for s in mine if s["state"] in ("ok", "ask") and s["values"].get("fact")]
            note, certs = Markup(", ").join(facts), False
            if keys[0] == "person" and person:
                # Who was found, and the groups that the next step's question is about.
                who = person["name"] or person["login"]
                note = t("sso.try_groups", who=who, groups=", ".join(person["groups"])) if person["groups"] else t("sso.try_no_groups", who=who)
        out.append({"state": "bad" if stopped else asks["state"] if asks else mine[-1]["state"], "label": t(f"sso.step_{keys[0]}"),
                    "note": note, "certs": certs})
    return out


def doors(keys):
    """The places a service signs people in at, as the chips name them."""
    return [{"key": key, "words": t(words), "mark": mark} for key, words, mark in DOORS if key in (keys or ())]


def address_of(row):
    """Where a service is: its issuer, or its directory's first address without the way it is reached by."""
    s = row["settings"]
    return s.get("issuer") or "".join(s.get("urls") or [""][:1]).partition("://")[2]


def host_of(row):
    """The service's host alone, as its tile's sentence names it."""
    s = row["settings"]
    return urllib.parse.urlsplit(s.get("issuer") or (s.get("urls") or [""])[0]).hostname or ""


def rules_of(row):
    """A service's rules as the steps have them, from the sign-in module's own (a list read in order, the first that fits
    decides): {"who": all | groups | domain | linked, "groups", "domain", "admins"}."""
    rules = (row.get("rules") or {}).get("rules") or []
    admins = [r["group"] for r in rules if r.get("role") == "admin" and r.get("group")]
    groups = [r["group"] for r in rules if r.get("role") == "player" and r.get("group")]
    domain = next((r["has"] for r in rules if r.get("claim") == "hd"), "")
    who = ("linked" if not row.get("make_accounts", True) else "domain" if domain else "groups" if groups else "all")
    return {"who": who, "groups": groups, "domain": domain, "admins": admins}


def who_words(row):
    """Who may sign in with a service, in one line: everyone, the groups or the domain named, or the linked accounts."""
    r = rules_of(row)
    if r["who"] == "groups":
        return t("sso.who_groups_short", groups=", ".join(r["groups"]))
    if r["who"] == "domain":
        return t("sso.who_domain_short", domain=r["domain"])
    return t("sso.who_linked_short" if r["who"] == "linked" else "sso.who_all_short")


def state(row):
    """A service's state: its lamp, its word, what its tile says, and the one thing its button does (change, on, try, test,
    secret). What stops every sign-in comes before what may: off, a secret that cannot be read, an address the service does
    not know, no answer."""
    ldap = row["kind"] == "ldap"
    if not row.get("on"):
        return {"key": "off", "lamp": "off", "words": t("sso.state_off"), "sum": t("sso.sum_off"), "go": "on"}
    if row.get("problem") in ("secret_unreadable", "secret_missing"):
        return {"key": "secret", "lamp": "wait", "go": "secret",
                "words": t("sso.state_password") if ldap else t("sso.state_secret"),
                "sum": t("sso.sum_password") if ldap else t("sso.sum_secret")}
    if row.get("problem"):
        # A part of this server the kind needs is not installed.
        return {"key": "down", "lamp": "bad", "words": t("sso.state_cannot"), "go": "test",
                "sum": stop_words(row["problem"], {"library": "ldap3" if ldap else "PyJWT"})}
    if (row.get("returns") or {}).get("moved"):
        return {"key": "address", "lamp": "wait", "words": t("sso.state_address"), "sum": t("sso.sum_address"), "go": "try"}
    if row.get("fail_at") and row["fail_at"] > (row.get("ok_at") or 0):
        return {"key": "down", "lamp": "bad", "words": t("sso.state_down"), "go": "test",
                "sum": stop_words(row.get("fail_why"), {**known(row), **(row.get("fail_values") or {})}),
                "since": t("sso.since", ago=ago(row["fail_at"]))}
    # In use: its button changes it; a service nobody has signed in with yet is tried first (a return address that is not
    # registered there shows only then).
    return {"key": "on", "lamp": "on", "words": t("sso.state_on"), "go": "change" if ldap or row.get("ok_at") else "try",
            "sum": t("sso.sum_ldap", host=host_of(row)) if ldap else t("sso.sum_oidc", host=host_of(row))}


def stop_words(why, values):
    """What stops a service, as its tile's sentence: with its full stop, but after an address or a name at its end."""
    text = sentence(why_words(why, values), values.values())
    return text if any(v and text.endswith(str(soft(v))) for v in values.values()) else text + "."


def event(e):
    """One of a service's last sign-ins: when, who, where, and what came of it with its lamp."""
    words, lamp = OUTCOMES.get(e["outcome"], OUTCOMES["refused"])
    who = e.get("who") or ""
    # Its reason under it, but for those the outcome says whole.
    why = why_words(e.get("why"), {"login": who, **(e.get("values") or {})}) if e["outcome"] in ("refused", "down", "not_allowed", "off") else ""
    return {"ago": ago(e["at"]), "at": datetime.datetime.fromtimestamp(e["at"]).strftime("%Y-%m-%d %H:%M"), "who": who,
            "door": next((d for d in doors([e.get("door")])), None), "words": t(words), "lamp": lamp, "why": sentence(why, (who,))}


def service(row, first=False, last=False):
    """A service's row (the sign-in module's public() with its return address' state and its last sign-ins) as its tile, its
    details and its change read it."""
    # settings.py is imported once the API's table is there, as lifecycle.py does it.
    from . import settings
    preset = BY_KEY.get(row.get("preset")) or BY_KEY[row["kind"]]
    s, rules = row["settings"], rules_of(row)
    ldap = row["kind"] == "ldap"
    # The details' facts, in the order a person checks them: what it is, where, its account, who.
    facts = [(t("sso.row_kind"), t("sso.kind_ldap" if ldap else "sso.kind_oidc", name=service_name(preset)), False)]
    if ldap:
        facts += [(t("db.field_host"), address_of(row), True),
                  (t("db.field_tls"), "LDAPS" if (s.get("urls") or [""])[0].startswith("ldaps:") else "StartTLS", False),
                  (t("sso.account"), s.get("bind_dn", ""), True), (t("sso.base"), s.get("base") or t("sso.base_auto"), bool(s.get("base")))]
    else:
        facts += [(t("sso.f_issuer"), s.get("issuer", ""), True), (t("sso.client_id"), s.get("client_id", ""), True)]
    facts += [(t("sso.row_who"), who_words(row), False),
              (t("sso.row_admins"), t("sso.admins_group", group=", ".join(rules["admins"])) if rules["admins"] else t("sso.admins_accounts"), False)]
    # The certificates of the owner's own, each with its subject, its end and its fingerprint.
    certs = [(t(words), settings.cert_line(s[name])) for name, words in (("ca", "set.row_ca"), ("client_cert", "db.field_cert")) if s.get(name)]
    return {"id": row["id"], "kind": row["kind"], "name": row["name"], "preset": preset, "mark": preset["mark"],
            "state": state(row), "doors": doors(row.get("doors")), "facts": facts, "certs": certs,
            "last": t("sso.last", ago=ago(row["ok_at"])) if row.get("ok_at") else t("sso.last_none"),
            "return_url": (row.get("returns") or {}).get("now", ""), "events": [event(e) for e in (row.get("events") or [])[:5]],
            "on": bool(row.get("on")), "first": first, "last_place": last, "form": form_values(row)}


def form_values(row):
    """A service's settings as the steps that change it start with (never its secret): the answers its preset asks (answers,
    read back by the sign-in module), and the rest as it is kept."""
    s, rules = row["settings"], rules_of(row)
    at = urllib.parse.urlsplit((s.get("urls") or [""])[0])
    tls = "starttls" if at.scheme == "ldap" else "ldaps"
    # An authority or a certificate kept as its own text is shown by its subject, one at a path by the path.
    pem = {name: s.get(name) or "" for name in ("ca", "client_cert")}
    return dict(row.get("answers") or {}, **{k: s.get(k, "") for k in ("issuer", "client_id", "scopes", "claim_login", "claim_groups", "bind_dn", "base", "filter", "groups_base", "attr_login", "attr_id", "sign_out_there")},
                host=at.hostname or "", port=at.port or {"ldaps": 636, "starttls": 389}[tls], tls=tls, ca=pem["ca"], cert=pem["client_cert"],
                who=rules["who"], groups=", ".join(rules["groups"]), domain=rules["domain"], admins=", ".join(rules["admins"]),
                doors=list(row.get("doors") or []), name=row["name"])


def new_values():
    """What the steps that add a service start with: the defaults a service without groups or rules works with."""
    return {"port": 636, "tls": "ldaps", "who": "all", "doors": ["site", "launcher"]}


def choices(return_url):
    """The presets as the cards and the steps read them: the words of their names and fields, and whether each takes this
    server's return address."""
    out = []
    for p in PRESETS:
        why = fits(p, return_url) if p["kind"] == "oidc" else None
        out.append({"key": p["key"], "kind": p["kind"], "name": service_name(p), "button": button_name(p), "mark": p["mark"],
                    "fields": [field(p, name) for name in p.get("asks", ())], "register": t(p["register"]) if p.get("register") else "",
                    "fit": t(FIT_WORDS[why], name=p["name"]) if why else "", "fit_why": why or "",
                    "account": p.get("account", ""), "filter": t("sso.filter_auto", example=p["filter"]) if p.get("filter") else "",
                    "attrs": p.get("attrs", ("", "")), "anyone": bool(p.get("anyone"))})
    return out


def field(preset, name):
    """One answer of the step "Address" for a preset: its name in the form, its label, its example."""
    words, most, is_url = ASKS[name]
    product = preset["name"] if not preset["name"].startswith("sso.") else ""
    # The first answer has the preset's example; a realm's and a slug's say nothing more than their label.
    return {"name": name, "label": t(words, name=product) if "{name}" in strings.STRINGS["en"][words] else t(words), "max": most,
            "url": is_url, "example": preset["example"] if name == preset["asks"][0] else ""}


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
    """The sign-in services as the sign-in module gives them to a page, in their order: none until it answers here."""
    return []


def return_url():
    """The address every service sends people back to, at this server's public address."""
    return windows_client.site_url(core.site_scheme(core.server_health()) == "https", core.PUBLIC_HOST) + "/opendmtq/sso/callback"


def ways(door, listed=None):
    """What a sign-in page shows of the services that serve its door: the buttons (each its name, its mark and where it
    begins), and the directories whose ID works in the form."""
    serving = [r for r in (rows() if listed is None else listed) if r.get("on") and door in (r.get("doors") or ())]
    buttons = [{"id": r["id"], "name": r["name"], "mark": (BY_KEY.get(r.get("preset")) or BY_KEY["oidc"])["mark"]}
               for r in serving if r["kind"] == "oidc"]
    return {"buttons": buttons, "ldap": ", ".join(r["name"] for r in serving if r["kind"] == "ldap")}


def landing(state, name="", mark=None, outcome="", why="", who="", account="", to="", form=None, result=None):
    """The page a browser lands on between a service and this server (templates/signin_land.html), by its state:
        hand      signed in at the service, on the way to the site (to, with the fields its form takes: the one-time sign-in)
        open      a one-time link opened: its key, which is in the address behind the # alone, sent on (to) with form's fields
        refused   a sign-in that did not go through: what its person is told of it (said()), and the way back (to)
        tried     what the owner's trial sign-in came to: who it is there and what they are here, or why it stopped
        link      an account about to be linked: the button that goes to the service (to, with the link's fields)
        linked    it is linked
        gone      its link was used, or its time is over
    name, mark: the service's. Returns the template's values: the title, one line, rows of facts, one button (form: the
    fields it posts, None for a plain way on; auto: it is sent by itself)."""
    out = {"mark": mark, "tone": "ok", "title": "", "line": "", "fix": "", "rows": [], "to": "", "form": None, "auto": False, "go": "", "after": ""}
    if state == "hand":
        out.update(title=t("sso.land_hand"), line=t("sso.land_hand_line", name=name), to=to, form=form, auto=True, go=t("sso.land_go"))
    elif state == "open":
        out.update(title=t("sso.land_open"), to=to, form={**(form or {}), "key": ""}, auto=True, go=t("sso.land_go"))
    elif state == "refused":
        out.update(tone="bad", title=t("sso.land_refused"), line=said(outcome, why, name, who, account), to=to, go=t("sso.land_again"))
    elif state == "tried":
        out.update(title=t("sso.land_tried" if result["ok"] else "sso.land_tried_not"), tone="ok" if result["ok"] else "bad", after=t("sso.land_close"))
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
            out["rows"] += [(t("sso.land_groups"), ", ".join(result.get("groups") or []) or t("sso.land_groups_none")), (t("sso.land_rights"), t(rights))]
    elif state == "link":
        out.update(tone="link", title=t("sso.land_link"), line=t("sso.land_link_line", account=account, name=name), to=to, form=form, go=t("sso.button", name=name))
    elif state == "linked":
        out.update(title=t("sso.land_linked"), line=t("sso.land_linked_line", account=account, name=name), to="/opendmtq/", go=t("sso.land_site"))
    else:
        out.update(mark=None, tone="bad", title=t("sso.land_link_gone"), line=t("sso.land_link_gone_line"))
    return out


def linkable():
    """The services an account can be linked to on the Accounts page, in their order: what its sheet chooses from."""
    return [{"id": r["id"], "kind": r["kind"], "name": r["name"], "mark": (BY_KEY.get(r.get("preset")) or BY_KEY[r["kind"]])["mark"]}
            for r in rows() if r.get("on")]


def links():
    """Every account's people at the services, as the sign-in module gives them (links.by_account()): {the account's ID in
    lower case: [{"provider", "name"}]}. None until it answers here."""
    return {}


def person_line(login, person=None, why="", account=""):
    """A directory's person looked up to be linked, as the sheet's list says it: the person, with the account they are linked
    to already, where they are; or why nobody was found. A list of one line (lifecycle.keep_check)."""
    if person is None:
        return [{"state": "bad", "label": t("sso.step_base"), "note": sentence(why_words(why, {"login": login}), (login,)), "certs": False}]
    return [{"state": "ask" if account else "ok", "label": person["name"] or person["login"], "certs": False,
             "note": t("sso.link_taken", account=account) if account else person["login"]}]


def account_links():
    """The same for the Accounts page's rows: {the account's ID in lower case: [{"id", "service", "mark", "who"}]}."""
    by = {r["id"]: r for r in rows()}
    return {account: [{"id": one["provider"], "service": by[one["provider"]]["name"], "who": one["name"],
                       "mark": (BY_KEY.get(by[one["provider"]].get("preset")) or BY_KEY[by[one["provider"]]["kind"]])["mark"]}
                      for one in mine if one["provider"] in by]
            for account, mine in links().items()}


def page_values():
    """Everything the Sign-in page reads."""
    listed = rows()
    back = return_url()
    return {"local": local_accounts(), "services": [service(r, i == 0, i == len(listed) - 1) for i, r in enumerate(listed)],
            "choices": choices(back), "return_url": back, "new": new_values(),
            # The check's lines as they wait, before a person is given to try.
            "checks": {kind: [t(f"sso.step_{keys[0]}") for keys in lines if keys[0] not in ASKED_FOR] for kind, lines in CHECK_LINES.items()}, "doors": doors([d[0] for d in DOORS])}


@app.route(BASE + "/signin", methods=["GET"])
def signin_page():
    """What people sign in with: a tile each, and the steps that add and change one. A step's check comes back in the steps'
    own list (lifecycle.keep_check)."""
    return render_template("signin.html", page=page_values(), check=session.pop("settings_check", None))
