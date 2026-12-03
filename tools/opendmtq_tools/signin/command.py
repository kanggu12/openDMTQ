"""The sign-in services from a terminal (cli/opendmtq_cli/signin.py): each step of `./opendmtq signin` on the server's database,
as the Sign-in page, the Accounts page and the API do it (owner.py), its answer in plain data with the page's English words.

    act(db, what, base, args)       what: one of ACTIONS; base: this server's address; args: the action's own
        {"ok": True, ...}           what it came to
        {"ok": False, "why", "says", "fields"}      why it was not done, in words, with the fields that are not right: [[the owner's
                                    name of the field, the words]]
"""

import functools
import time

from .. import strings
from . import handoff, links, owner, presets, providers, trial
from .errors import BadFields, LinksAsked, SignInError

# The page's words in the terminal's language.
say = functools.partial(strings.text, "en")

# A service's state in the page's word for it (a directory has a password where the others have a secret).
STATES = {"unfinished": "sso.state_unfinished", "off": "sso.state_off", "secret": "sso.state_secret", "cannot": "sso.state_cannot",
          "address": "sso.state_address", "down": "sso.state_down", "on": "sso.state_on"}
DOORS = {"site": "sso.door_site", "launcher": "sso.door_launcher", "admin": "sso.door_admin"}
CAME = {"ok": "sso.came_ok", "wrong": "sso.came_wrong", "off": "sso.came_off", "not_allowed": "sso.came_not_allowed", "down": "sso.came_down",
        "refused": "sso.came_refused"}
ASKS = {"address": "sso.f_address", "realm": "sso.f_realm", "tenant": "sso.f_tenant", "application": "sso.f_slug", "issuer": "sso.f_issuer"}
FITS = {"https": "sso.fit_https", "domain": "sso.fit_domain", "both": "sso.fit_both"}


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
    row = db.execute("SELECT name FROM SiteUser WHERE name = ?", (str(name).strip(),)).fetchone()
    if row is None:
        raise Stopped("account_not_found", say("acc.gone", name=name))
    return row[0]


def view(db, provider, base):
    """A service as the terminal shows it: what the API says of it, with the page's words."""
    row = owner.row(db, provider, base)
    out, known = owner.shown(row), owner.known(row)
    values = out.pop("fail_values") or {}
    ldap = row["kind"] == "ldap"
    out["state_words"] = say("sso.state_password" if out["state"] == "secret" and ldap else STATES[out["state"]])
    out["service"] = presets.preset(row["preset"])["name"]
    out["where"] = known["address"]
    out["door_words"] = [say(key) for door, key in DOORS.items() if door in out["doors"]]
    people = out["settings"]
    out["who_words"] = (say("sso.who_groups_short", groups=", ".join(people["groups"])) if people["who"] == "groups" else
                        say("sso.who_domain_short", domain=people["domain"]) if people["who"] == "domain" else
                        say("sso.who_linked_short") if people["who"] == "linked" else say("sso.who_all_short"))
    out["admin_words"] = say("sso.admins_group", group=", ".join(people["admin_groups"])) if people["admin_groups"] else say("sso.admins_accounts")
    out["fail_says"] = reason(out["fail_why"], {**known, **values}, row["name"]) if out["fail_why"] else ""
    out["signins"] = [{**{k: e[k] for k in ("at", "who", "account")}, "door_words": say(DOORS[e["door"]]) if e["door"] in DOORS else "",
                       "came": say(CAME.get(e["outcome"], "sso.came_refused")),
                       "says": reason(e["why"], {"login": e["who"], **e["values"]}, row["name"]) if e["why"] else ""} for e in out["signins"]]
    return out


def listed(db, base, args):
    """Every service, in the order people see them in."""
    return {"items": [view(db, p, base) for p in providers.listed(db)]}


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

def steps_of(answer, name):
    """A test's steps with their words."""
    return [{"state": one["state"], "label": w["label"], "note": w["note"], "fix": w["fix"]}
            for one in answer["steps"] for w in [trial.words(say, one, name)]]


def tested(db, given, provider_id, base, login, name):
    """A test: {"passed", "steps", "person", "linked"}."""
    answer = owner.test(db, given, provider_id, base, login)
    person = (answer.get("found") or {}).get("person")
    return {"passed": answer["ok"], "steps": steps_of(answer, name), "linked": answer["linked"],
            "person": {k: person[k] for k in ("login", "name", "email", "groups")} if person else None}


def test(db, base, args):
    """A service tested: as it is, or with changes that are not kept (given); login: a directory's person to look up."""
    provider = named(db, args["service"])
    return {"name": provider.name, **tested(db, args.get("given") or {}, provider.id, base, args.get("login", ""), provider.name)}


def try_new(db, base, args):
    """A service that is not added, tested as given says it."""
    given = args["given"]
    owner.of_preset(given.get("preset"))
    name = given.get("name") or presets.preset(given["preset"])["name"]
    return {"name": name, **tested(db, given, "", base, args.get("login", ""), name)}


def add(db, base, args):
    """A service added, and turned on unless given says otherwise."""
    made = owner.add(db, {"on": True, **args["given"]})
    note(db, args, "signin_page:add", made.name)
    return {"service": view(db, made, base), "says": say("sso.done_on", name=made.name) if made.on else f"{made.name} is added, and off."}


def change(db, base, args):
    """A service changed; what given leaves out stays as it is."""
    old, given = named(db, args["service"]), args["given"]
    new = owner.change(db, old.id, given)
    # Which of the page's two changes it is, for the record.
    people = given and set(given) <= {*owner.PEOPLE, "doors", "name"}
    note(db, args, "signin_page:who" if people else "signin_page:connect", new.name)
    return {"service": view(db, new, base), "says": say("sso.done_change", name=new.name)}


def turn(db, base, args):
    """A service turned on or off."""
    old, on = named(db, args["service"]), args["on"]
    if old.on == on:
        raise Stopped("already_so", f"{old.name} is {'on' if on else 'off'} already.")
    new = providers.turn(db, old.id, on)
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
    return {"name": provider.name, "url": made["url"], "expires": made["expires"], "trial": made["result"]}


def trial_came(db, base, args):
    """What came of that sign-in: {"done": False} until the browser is back."""
    result = handoff.trial_result(db, args["trial"])
    if result is None:
        return {"done": False}
    # What they are here, as the page between says it.
    rights = {"admin": "sso.land_admin", "player": "sso.land_player"}.get(result.get("role"), "sso.land_nowhere")
    return {"done": True, "passed": result["ok"], "says": reason(result["why"], result.get("values"), args.get("name", "")) if result.get("why") else "",
            "who": result.get("who") or "", "email": result.get("email") or "", "groups": list(result.get("groups") or []),
            "account": say("sso.land_id_new", id=result["account"]) if result.get("account") and result.get("new") else result.get("account") or "",
            "rights": say(rights) if result.get("who") else ""}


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


ACTIONS = {"list": listed, "presets": choices, "try-new": try_new, "test": test, "add": add, "change": change, "turn": turn, "order": order,
           "remove": remove, "trial": trial_address, "trial-came": trial_came, "link": link, "unlink": unlink}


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
        return {"ok": False, "why": "bad_fields", "says": "", "fields": [[name, say(f"sso.field_{why}")] for name, why in fields.items()]}
    except LinksAsked as e:
        return {"ok": False, "why": "links_asked", "says": "", "linked": e.linked}
    except SignInError as e:
        return {"ok": False, "why": e.why, "says": reason(e.why, e.values)}
