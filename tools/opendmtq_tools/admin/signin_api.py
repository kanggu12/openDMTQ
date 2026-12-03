"""The API's routes of the sign-in services (docs/api.md: Sign-in, and the accounts' links): the same functions as the Sign-in
page's and the Accounts page's forms call (signin_work.py), their bodies in the owner's names (signin/owner.py)."""

from ..signin import owner, presets, trial
from . import api, core, signin_page, signin_work
from .core import plain, t

# What a change says of who signs in, and where: the page's second way to change a service, for the record of changes.
PEOPLE = (*owner.PEOPLE, "doors", "name")


def provider_view(row):
    """A service: what it is set to, its state and what that says, its last sign-ins. Never a secret."""
    out = owner.shown(row)
    state = signin_page.state(row)
    # The reason's own values go into its words alone.
    out.pop("fail_values")
    out["says"] = plain(state["sum"])
    out["fail_says"] = reason(row["fail_why"], {**owner.known(row), **(row["fail_values"] or {})}) if row["fail_why"] else None
    out["signins"] = [{**{k: e[k] for k in ("at", "door", "who", "account", "outcome")}, "why": e["why"] or None,
                       "says": reason(e["why"], {"login": e["who"], **e["values"]}) if e["why"] else None} for e in out["signins"]]
    return out


def reason(why, values):
    """A reason in the owner's words, as the page has them."""
    return plain(signin_page.sentence(signin_page.why_words(why, values), values.values()))


def answered(provider, status=200):
    """A service as it is now, after a change."""
    return {"provider": provider_view(signin_work.row_of(provider))}, status


def test_view(answer, name):
    """A test's answer: its steps, each with what it found or why it stopped, in words; who was looked up; how many accounts a
    change would ask about."""
    steps = []
    for one in answer["steps"]:
        said = trial.words(core.tp, one, name)
        steps.append({"step": said["key"], "label": said["label"], "state": said["state"], "why": one["why"] or None, "says": said["note"], "fix": said["fix"]})
    person = (answer.get("found") or {}).get("person")
    return {"ok": answer["ok"], "steps": steps, "linked": answer["linked"],
            "person": {k: person[k] for k in ("login", "name", "email", "groups")} if person else None}


@api.handler
def signin_presets(args):
    """GET /sign-in/presets: the first step's cards, each with what it is asked and the return address it would have."""
    out = []
    for preset in signin_page.choices(signin_work.new_addresses()):
        oidc = preset["kind"] == "oidc"
        out.append({"preset": preset["key"], "name": plain(preset["name"]), "kind": preset["kind"],
                    "asks": [f["name"] for f in presets.preset(preset["key"])["ask"]],
                    "key": preset["end"] or None, "return_url": preset["back"] or None,
                    "register": plain(preset["register"]) if oidc else None, "fits": not preset["fit"], "fit_says": plain(preset["fit"]) or None})
    return {"items": out}


@api.handler
def signin_providers(args):
    """GET /sign-in/providers: the page's tiles, in the order people see the services in."""
    return {"items": [provider_view(row) for row in signin_work.rows()]}


@api.handler
def signin_provider_add(args):
    """POST /sign-in/providers: the steps that add one, their last included unless on says otherwise."""
    return answered(signin_work.add({"on": True, **args}), 201)


@api.handler
def signin_provider(args):
    """GET /sign-in/providers/{provider}: one of them."""
    return answered(signin_work.found(args["provider"]))


@api.handler
def signin_provider_change(args):
    """PUT /sign-in/providers/{provider}: the page's two changes of one, what is left out as it was."""
    provider = args.pop("provider")
    new = signin_work.change(provider, args, "who" if args and set(args) <= set(PEOPLE) else "connect")
    return {**answered(new)[0], "unlinked": new.unlinked}


@api.handler
def signin_provider_remove(args):
    """DELETE /sign-in/providers/{provider}: the page's Remove."""
    name, linked = signin_work.remove(args["provider"])
    return {"deleted": name, "unlinked": linked}


@api.handler
def signin_provider_enable(args):
    """POST /sign-in/providers/{provider}/enable: the page's Turn on."""
    return answered(signin_work.turn(args["provider"], True))


@api.handler
def signin_provider_disable(args):
    """POST /sign-in/providers/{provider}/disable: the page's Turn off."""
    return answered(signin_work.turn(args["provider"], False))


@api.handler
def signin_order(args):
    """PUT /sign-in/order: the page's Earlier and Later, the whole order at once."""
    signin_work.order(args["providers"])
    return {"items": [provider_view(row) for row in signin_work.rows()]}


@api.handler
def signin_test(args):
    """POST /sign-in/test: the steps' check of a service that is not added."""
    login = args.pop("login", "")
    return test_view(signin_work.test(args, login=login.strip()), args.get("name", ""))


@api.handler
def signin_provider_test(args):
    """POST /sign-in/providers/{provider}/test: a tile's Test, or a change's check."""
    provider, login = args.pop("provider"), args.pop("login", "")
    name = signin_work.found(provider).name
    return test_view(signin_work.test(args, provider, login.strip()), name)


@api.handler
def signin_provider_try(args):
    """POST /sign-in/providers/{provider}/try: the page's trial sign-in, as an address to open in a browser."""
    made = signin_work.trial(args["provider"])
    return {"url": made["url"], "expires": made["expires"], "trial": made["result"]}


@api.handler
def signin_trial(args):
    """GET /sign-in/trials/{trial}: what came of it, as the page between says it."""
    result = signin_work.trial_result(args["trial"])
    if result is None:
        return {"done": False, "result": None}
    values = result.get("values") or {}
    return {"done": True, "result": {"ok": result["ok"], "why": result.get("why") or None, "says": reason(result["why"], values) if result.get("why") else None,
                                     **{k: result.get(k) or "" for k in ("who", "email", "account")}, "new": bool(result.get("new")),
                                     "groups": list(result.get("groups") or []), "rights": result.get("role") or None}}


@api.handler
def account_signin_link(args):
    """POST /accounts/{account}/sign-in: the Accounts page's Link a sign-in service."""
    made = signin_work.link(args["account"], args["provider"], (args.get("login") or "").strip())
    return {"account": api.one_account(args["account"]), "person": made.get("person"), "url": made.get("url"), "expires": made.get("expires")}


@api.handler
def account_signin_unlink(args):
    """DELETE /accounts/{account}/sign-in/{provider}: the Accounts page's button that takes a link away."""
    signin_work.unlink(args["account"], args["provider"])
    return {"account": api.one_account(args["account"])}
