"""The sign-in services from a terminal (cli/opendmtq_cli/signin.py): each step of `./opendmtq signin` on the server's database,
as the Sign-in page, the Accounts page and the API do it (owner.py), its answer in plain data with the page's English words.

    python3 -m opendmtq_tools.signin.command BY [https]      what "attention" answers as a JSON line, where the admin pages run and
                                    with their settings: ./opendmtq status and doctor ask it there (Docker Compose)
    act(db, what, base, args)       what: one of ACTIONS; base: this server's address; args: the action's own, with by: the command
        {"ok": True, ...}           what it came to
        {"ok": False, "why", "says", "fields"}      why it was not done, in words, with the fields that are not right: [[the owner's
                                    name of the field, the words]]
"""

import functools
import json
import sys
import time

from .. import owner as server_owner
from .. import strings
from . import handoff, links, owner, presets, providers, trial
from .errors import BadFields, LinksAsked, SignInError

# The page's words in the terminal's language.
say = functools.partial(strings.text, "en")

DOORS = {"site": "sso.door_site", "launcher": "sso.door_launcher", "admin": "sso.door_admin"}
ASKS = {"address": "sso.f_address", "realm": "sso.f_realm", "tenant": "sso.f_tenant", "application": "sso.f_slug", "issuer": "sso.f_issuer"}
FITS = {"https": "sso.fit_https", "domain": "sso.fit_domain", "both": "sso.fit_both"}

# What makes a reason pass, where the pages' own line names a step or a button of theirs: the same by the command's options.
FIXES = {
    "tls_authority": "--ca FILE gives that authority's certificate.",
    "client_cert_needed": "--client-cert FILE and --client-key FILE give the client certificate and its key.",
    "secret_missing": "{secret} gives it.",
    "secret_unreadable": "{secret} gives it again.",
    "bind_needed": "--bind-dn and --bind-password-file give a service account that can read people and groups.",
    "base_unknown": "Without --base it is found in the directory.",
    "base_empty": "The place (--base) or the filter (--filter) does not fit the people there, or the service account has no right to read them.",
    "no_subject": "The lasting ID (--attr-id) is an attribute every person has: objectGUID, entryUUID, ipaUniqueID or nsUniqueId.",
    "several": "The place (--base) or the filter (--filter) has to leave one of them.",
    "rules_refuse": "--who, --group and --domain say who can sign in.",
    "no_account": "{by} signin link ACCOUNT \"{name}\" links one; --who all has accounts made at the first sign-in.",
    "return_https": "This server has an https address once it is on the internet by a name (docs/internet.md).",
}
SECRET = {"oidc": "--client-secret-file FILE (- to type it)", "ldap": "--bind-password-file FILE (- to type it)"}


class Stopped(Exception):
    """What cannot be done for a reason of the command's own: (why, the words)."""


def reason(why, values, name=""):
    """Why something did not go through, as a line of its own."""
    text = trial.why_words(say, why, **{"name": name, **(values or {})})
    # A name or an address at its beginning stays as it is.
    return text if any(v and text.startswith(str(v)) for v in (values or {}).values()) else text[:1].upper() + text[1:]


# ------------------------------------------------------------------------------------------------ what there is

def named(db, name):
    """The service of a name or an id."""
    listed = providers.listed(db)
    found = next((p for p in listed if p.id == name), None) or next((p for p in listed if p.name.casefold() == str(name).strip().casefold()), None)
    if found is None:
        raise Stopped("provider_not_found", f"There is no sign-in service named {name}.")
    return found


def account_of(db, name):
    """An account's ID as it is written here."""
    name = str(name).strip()
    row = db.execute("SELECT name FROM SiteUser WHERE name = ?", (name,)).fetchone()
    if row is None:
        kept = server_owner.read_key(db)
        if kept and kept[0].casefold() == name.casefold():
            raise Stopped("owners_id", f"{kept[0]} is the owner's ID. It signs in with its own password, and is linked to no service.")
        raise Stopped("account_not_found", f"There is no account named {name}.")
    return row[0]


def view(db, provider, base):
    """A service as the terminal shows it: what the API says of it, with the page's words."""
    row = owner.row(db, provider, base)
    out, known = owner.shown(row), owner.known(row)
    values = out.pop("fail_values") or {}
    out["state_words"] = say(owner.state_words(row))
    out["service"] = presets.preset(row["preset"])["name"]
    out["where"] = known["address"]
    out["door_words"] = [say(key) for door, key in DOORS.items() if door in out["doors"]]
    people = out["settings"]
    out["who_words"] = (say("sso.who_groups_short", groups=", ".join(map(owner.called, people["groups"]))) if people["who"] == "groups" else
                        say("sso.who_domain_short", domain=people["domain"]) if people["who"] == "domain" else
                        say("sso.who_linked_short") if people["who"] == "linked" else say("sso.who_all_google" if row["preset"] == "google" else "sso.who_all"))
    out["admin_words"] = say("sso.admins_group", group=", ".join(map(owner.called, people["admin_groups"]))) if people["admin_groups"] else say("sso.admins_accounts")
    # Where a directory's are, under their names.
    out["who_places"], out["admin_places"] = owner.places(people["groups"] if people["who"] == "groups" else ()), owner.places(people["admin_groups"])
    out["fail_says"] = reason(out["fail_why"], {**known, **values}, row["name"]) if out["fail_why"] else ""
    out["signins"] = [{**{k: e[k] for k in ("at", "who", "account")}, "door_words": say(DOORS.get(e["door"]) or owner.OWNERS[e["door"]][0]),
                       "came": say(owner.came(e)),
                       "says": reason(e["why"], {"login": e["who"], **e["values"]}, row["name"]) if e["why"] else ""} for e in out["signins"]]
    return out


def listed(db, base, args):
    """Every service, in the order people see them in."""
    return {"items": [view(db, p, base) for p in providers.listed(db)]}


def attention(db, base, args):
    """The services that are on and sign nobody in as they stand, each with why and what there is to do about it, as the Status
    page says it: {"items": [{"name", "says"}]}."""
    by, out = args.get("by", ""), []
    for p in providers.listed(db):
        row = owner.row(db, p, base, 0)
        state, change = owner.state_of(row), f"{by} signin change \"{p.name}\""
        if state == "secret":
            says = (f"nobody can sign in until its {'password' if p.kind == 'ldap' else 'client secret'} is entered again: {change} "
                    f"{'--bind-password-file' if p.kind == 'ldap' else '--client-secret-file'} -")
        elif state == "address":
            says = f"nobody can sign in until its redirect address is registered there: {row['returns']['now']}"
        elif state == "cannot":
            says = f"nobody can sign in. {reason(row['problem'], {'library': 'ldap3' if p.kind == 'ldap' else 'PyJWT'}, p.name)}. {say('sso.fix_no_library')}"
        elif state == "down":
            why = reason(row["fail_why"], {**owner.known(row), **(row["fail_values"] or {})}, p.name)
            says = f"nobody can sign in now. {why}. Test it: {by} signin test \"{p.name}\""
        else:
            continue
        out.append({"name": p.name, "says": says})
    return {"items": out}


def moved(db, base, args):
    """The services whose redirect address is another once this server is at base."""
    return {"items": owner.moved_addresses(db, base, say)}


def choices(db, base, args):
    """The services to choose from, each with what it is asked and the address to register there."""
    kept = [owner.row(db, p, base, 0) for p in providers.listed(db)]
    addresses, out = owner.new_addresses(base, kept), []
    for p in presets.PRESETS:
        _, address = addresses.get(p["id"], ("", ""))
        fit = owner.fits(p["id"], address) if address else None
        out.append({"preset": p["id"], "name": p["name"], "kind": p["kind"],
                    "asks": [{"name": f["name"], "label": say(ASKS[f["name"]], name=p["name"]) if p["kind"] == "oidc" else say("db.field_host"),
                              "example": f["example"]} for f in p["ask"]],
                    "return_url": address, "register": say(f"sso.reg_{p['id']}") if address else "", "fit_says": say(FITS[fit], name=p["name"]) if fit else ""})
    return {"items": out}


# ------------------------------------------------------------------------------------------------ what is done

def steps_of(answer, kind, name, by):
    """A test's steps with their words; what makes one pass by this command's own options."""
    here = {"secret": SECRET[kind], "by": by, "name": name}
    return [{"state": one["state"], "label": w["label"], "note": w["note"],
             "fix": FIXES[one["why"]].format(**here) if w["fix"] and one["why"] in FIXES else w["fix"]}
            for one in answer["steps"] for w in [trial.words(say, one, name)]]


def tested(db, given, provider_id, base, args, kind, name):
    """A test: {"passed", "steps", "person", "linked"}."""
    answer = owner.test(db, given, provider_id, base, args.get("login", ""))
    person = (answer.get("found") or {}).get("person")
    return {"passed": answer["ok"], "steps": steps_of(answer, kind, name, args.get("by", "")), "linked": answer["linked"],
            "person": {k: person[k] for k in ("login", "name", "email", "groups")} if person else None}


def test(db, base, args):
    """A service tested: as it is, or with changes that are not kept (given); login: a directory's person to look up."""
    provider = named(db, args["service"])
    return {"name": provider.name, **tested(db, args.get("given") or {}, provider.id, base, args, provider.kind, provider.name)}


def try_new(db, base, args):
    """A service that is not added, tested as given says it."""
    given = args["given"]
    owner.of_preset(given.get("preset"))
    name = given.get("name") or presets.preset(given["preset"])["name"]
    return {"name": name, **tested(db, given, "", base, args, presets.preset(given["preset"])["kind"], name)}


def add(db, base, args):
    """A service added, and turned on unless given says otherwise."""
    made = owner.add(db, {"on": True, **args["given"]}, base)
    note(db, args, "signin_page:add", made.name)
    return {"service": view(db, made, base), "says": say("sso.done_on", name=made.name) if made.on else f"{made.name} is added, and off."}


def change(db, base, args):
    """A service changed; what given leaves out stays as it is."""
    old, given = named(db, args["service"]), args["given"]
    new = owner.change(db, old.id, given, base)
    # Which of the page's two changes it is, for the record.
    people = given and set(given) <= {*owner.PEOPLE, "doors", "name"}
    note(db, args, "signin_page:who" if people else "signin_page:connect", new.name)
    return {"service": view(db, new, base), "says": say("sso.done_change_unlinked" if new.unlinked else "sso.done_change", name=new.name, n=new.unlinked)}


def turn(db, base, args):
    """A service turned on or off."""
    old, on = named(db, args["service"]), args["on"]
    if old.on == on:
        raise Stopped("already_so", f"{old.name} is {'on' if on else 'off'} already.")
    new = owner.turn(db, old.id, on, base)
    note(db, args, "signin_page:on" if on else "signin_page:off", new.name)
    return {"says": say("sso.done_on" if on else "sso.done_off", name=new.name)}


def order(db, base, args):
    """The services in the order of their names here; the others come after them."""
    providers.order(db, [named(db, name).id for name in args["services"]])
    note(db, args, "signin_page:order", "")
    return listed(db, base, args)


def remove(db, base, args):
    """A service removed: how many accounts were linked to it (look: only looked at, for the question before)."""
    old = named(db, args["service"])
    if args.get("look"):
        return {"name": old.name, "linked": links.count(db, old.id)}
    linked = providers.remove(db, old.id)
    note(db, args, "signin_page:remove", old.name)
    return {"name": old.name, "linked": linked, "says": say("sso.done_remove", name=old.name)}


def trial_address(db, base, args):
    """A one-time address for a sign-in of the owner's own, which signs nobody in here."""
    provider = named(db, args["service"])
    if provider.kind != "oidc":
        raise Stopped("no_trial", say("sso.no_trial", name=provider.name))
    made = handoff.open_once(db, base, "trial", provider.id)
    return {"name": provider.name, "url": made["url"], "expires": made["expires"]}


def link(db, base, args):
    """An account linked to its person at a service: a directory's at once, elsewhere by a one-time address for them."""
    account, provider = account_of(db, args["account"]), named(db, args["service"])
    if provider.kind == "ldap" and not args.get("login"):
        raise Stopped("nobody", f"{provider.name} is a directory: --login says who the account is there.")
    out = owner.link(db, provider, account, args.get("login") or "", base, args.get("owner", ""))
    note(db, args, "accounts_page:sso_link", f"{account}, {provider.name}")
    return {**out, "name": provider.name, "account": account,
            "says": say("sso.done_link", account=account, name=provider.name, person=out["person"]) if "person" in out else ""}


def unlink(db, base, args):
    """An account's link to a service taken away."""
    account, provider = account_of(db, args["account"]), named(db, args["service"])
    if not links.unlink(db, provider.id, account):
        raise Stopped("already_so", f"The account {account} is not linked to {provider.name}.")
    note(db, args, "accounts_page:sso_unlink", f"{account}, {provider.name}")
    return {"says": say("sso.done_unlink", account=account, name=provider.name)}


ACTIONS = {"list": listed, "attention": attention, "moved": moved, "presets": choices, "try-new": try_new, "test": test, "add": add, "change": change, "turn": turn, "order": order,
           "remove": remove, "trial": trial_address, "link": link, "unlink": unlink}


def note(db, args, what, target):
    """The change in the record of changes, as the pages write it (admin/insights.audit_note), by the command that made it."""
    db.execute("INSERT INTO AuditLog (at, what, target, named, who, extra) VALUES (?, ?, ?, ?, ?, ?)",
               (int(time.time()), what, target[:100], 1, args.get("by", ""), None))


def act(db, what, base, args):
    """One step (the module's docstring)."""
    try:
        return {"ok": True, **ACTIONS[what](db, base, args)}
    except Stopped as e:
        return {"ok": False, "why": e.args[0], "says": e.args[1]}
    except BadFields as e:
        preset = (args.get("given") or {}).get("preset") or (named(db, args["service"]).preset if args.get("service") else "")
        fields = owner.named(e.fields, preset)
        return {"ok": False, "why": "bad_fields", "says": "", "fields": [[name, owner.field_words(say, name, why, e.choices)] for name, why in fields.items()],
                # The places to choose from, where several groups have a name.
                "places": {name: [place for at in groups.values() for place in at] for name, groups in e.choices.items()}}
    except LinksAsked as e:
        return {"ok": False, "why": "links_asked", "says": "", "linked": e.linked}
    except SignInError as e:
        says = reason(e.why, e.values)
        return {"ok": False, "why": e.why, "says": f"{says}. {say('sso.fix_no_library')}" if e.why == "no_library" else says}


if __name__ == "__main__":
    import os

    from .. import server_data, windows_client
    with server_data.database() as con:
        print(json.dumps(act(con, "attention", windows_client.site_url("https" in sys.argv[2:], os.environ["PUBLIC_HOST"]), {"by": sys.argv[1]})))
