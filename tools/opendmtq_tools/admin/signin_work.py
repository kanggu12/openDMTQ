"""What the Sign-in page, the Accounts page and the API do to the sign-in services: each a function of its own, which the pages'
forms (signin_page.py, accounts.py) and the API's routes (signin_api.py) both call, so that they cannot differ. What the owner
says of a service comes in the names of signin/owner.py; what cannot be done is a Refused with the words for it, and with the
fields that are not right (fields: {the owner's name: why}). Every change is in the record of changes."""

from markupsafe import Markup

from ..signin import handoff, links, mapping, owner, providers
from ..signin.errors import BadFields, LinksAsked, SignInError
from . import auth, core, setup, this_pc
from .core import DB_ERRORS, Refused, changed, db, t, why

# The label of each field, for where its words stand alone (a page without its script, the record): the pages' own.
LABELS = {"preset": "sso.at_service", "key": "sso.redirect", "name": "sso.name", "doors": "sso.where_in", "address": "sso.at_where", "realm": "sso.f_realm",
          "tenant": "sso.f_tenant", "application": "sso.f_slug", "issuer": "sso.f_issuer", "client_id": "sso.client_id",
          "client_secret": "sso.client_secret", "scopes": "sso.scopes", "claim_login": "sso.claim_name", "claim_groups": "sso.claim_groups",
          "bind_dn": "sso.account", "bind_password": "db.field_password", "base": "sso.base", "filter": "sso.filter",
          "groups_base": "sso.groups_base", "attr_login": "sso.attr_login", "attr_id": "sso.attr_id", "tries": "sso.tries", "ca": "db.field_ca",
          "client_cert": "db.field_cert", "client_key": "set.file_key", "client_key_password": "db.field_key_password",
          "who": "sso.row_who", "groups": "sso.groups_short", "domain": "sso.domain", "admin_groups": "sso.admins"}


def refusal(error, preset_id="", name=""):
    """What stopped a change of a service (a SignInError or the database's own error), as the Refused that says it. preset_id:
    whose fields they are; name: the service's."""
    from . import signin_page
    if isinstance(error, BadFields):
        fields = owner.named(error.fields, preset_id)
        field, reason = next(iter(fields.items()), ("", "wrong_type"))
        # A path names a file on the server PC, which a container does not have.
        words = t("sso.field_only_text") if reason == "missing_file" and not setup.HOST_INSTALL else owner.field_words(t, field, reason, error.choices)
        label = t(LABELS[field]) if field in LABELS else field
        # Where a directory has several groups of a name: their places, to choose from.
        choices = [{"field": of, "group": group, "places": at} for of, groups in error.choices.items() for group, at in groups.items() if at]
        return Refused(400, "bad_fields", Markup("{}: {}").format(label, words), message=f"{field}: {core.plain(words)}", fields=fields,
                       says=core.plain(words), **({"choices": choices} if choices else {}))
    if isinstance(error, LinksAsked):
        return Refused(409, "links_asked", t("sso.why_links_asked", name=name, linked=error.linked), linked=error.linked)
    if isinstance(error, SignInError):
        status, code = {"provider_gone": (404, "provider_not_found"), "no_account": (404, "account_not_found")}.get(error.why, (409, error.why))
        # An account that is gone is said as the Accounts page says it.
        words = (t("acc.gone", name=error.values.get("login", "")) if error.why == "no_account"
                 else signin_page.sentence(signin_page.why_words(error.why, {"name": name, **error.values}), error.values.values()))
        return Refused(status, code, words)
    return Refused(503, "database_unavailable", t("err.db_title") + f": {why(error)}")


def done(work, preset_id="", name=""):
    """work(con) on the server's database, its result; what stops it is refused (refusal())."""
    try:
        with db() as con:
            return work(con)
    except (SignInError, *DB_ERRORS) as e:
        raise refusal(e, preset_id, name) from e


def found(provider_id):
    """The service of an id. Refused: 404."""
    provider = done(lambda con: providers.one(con, provider_id))
    if provider is None:
        raise refusal(SignInError("provider_gone"))
    return provider


# ------------------------------------------------------------------------------------------------ the services

def rows(signins=5):
    """Every service in its order, as the pages and the API read it (owner.row()), each with as many of its last sign-ins."""
    base = this_pc.site_url()
    return done(lambda con: [owner.row(con, p, base, signins) for p in providers.listed(con)])


def new_addresses(kept=None):
    """The return address a new service of each preset would have (owner.new_addresses()), beside rows() (kept)."""
    return owner.new_addresses(this_pc.site_url(), rows() if kept is None else kept)


def row_of(provider):
    """One service as rows() has it."""
    return done(lambda con: owner.row(con, provider, this_pc.site_url()))


def add(given):
    """A service added: the Provider. Noted as added only once it is kept for use: what the steps save on their way is not."""
    made = done(lambda con: owner.add(con, given, this_pc.site_url()), given.get("preset", ""))
    if made.on or not given.get("draft"):
        changed("signin_page:add", made.name)
    return made


def change(provider_id, given, what="connect"):
    """A service changed: the Provider. what: which of the page's changes it is, for the record."""
    old = found(provider_id)
    new = done(lambda con: owner.change(con, provider_id, given, this_pc.site_url()), old.preset, old.name)
    # The last step of the ones that add it: turned on for the first time.
    if old.never_on and new.on:
        changed("signin_page:add", new.name)
    elif not old.never_on:
        changed("signin_page:who" if what == "who" else "signin_page:connect", new.name)
    return new


def look(given, provider_id=""):
    """Whether a service could be kept as given says it, a directory's groups looked for there; nothing is kept."""
    old = found(provider_id) if provider_id else None
    done(lambda con: owner.look(con, given, provider_id), old.preset if old else given.get("preset", ""), old.name if old else "")


def turn(provider_id, on):
    """A service turned on or off: the Provider. Refused where it is so already."""
    old = found(provider_id)
    if old.on == bool(on):
        raise Refused(409, "already_so", message=f"{old.name} is {'on' if on else 'off'} already.")
    new = done(lambda con: owner.turn(con, provider_id, on, this_pc.site_url()), name=old.name)
    changed("signin_page:on" if on else "signin_page:off", new.name)
    return new


def move(provider_id, by):
    """A service one place earlier (-1) or later (1) in the order."""
    old = found(provider_id)
    done(lambda con: owner.move(con, provider_id, by), name=old.name)
    changed("signin_page:order", old.name)
    return old


def order(ids):
    """The services in the order of ids; one that it does not name comes after them."""
    done(lambda con: providers.order(con, ids))
    changed("signin_page:order")


def remove(provider_id):
    """A service removed: (its name, how many accounts were linked to it). The accounts stay."""
    old = found(provider_id)
    linked = done(lambda con: providers.remove(con, provider_id), name=old.name)
    if not old.never_on:
        changed("signin_page:remove", old.name)
    return old.name, linked


def test(given, provider_id="", login="", password=""):
    """The test of a service as given says it, kept or not (signin/trial.py's answer)."""
    preset = found(provider_id).preset if provider_id else given.get("preset", "")
    return done(lambda con: owner.test(con, given, provider_id, this_pc.site_url(), login, password), preset)


def trial(provider_id):
    """A one-time address for a sign-in of the owner's own through a service, which signs nobody in: {"url", "expires",
    "result"}."""
    provider = found(provider_id)
    # A directory has no page of its own to sign in on.
    if provider.kind != "oidc":
        raise Refused(409, "no_trial", t("sso.no_trial", name=provider.name))
    return done(lambda con: handoff.open_once(con, this_pc.site_url(), "trial", provider_id, lang=page_lang()), name=provider.name)


def trial_result(token):
    """What came of that sign-in, once: None until it is back."""
    return done(lambda con: handoff.trial_result(con, token))


# ------------------------------------------------------------------------------------------------ an account's people there

def person(provider_id, login, account=""):
    """A directory's person by their ID there, looked up with no password: (the Person, the account they are linked to or "").
    Refused where nobody is found, and, for an account they are to be linked to, where either is linked to another."""
    provider = found(provider_id)
    if provider.kind != "ldap":
        raise Refused(409, "not_a_directory", t("sso.not_a_directory", name=provider.name))
    return done(lambda con: owner.look_up(con, provider, login, account), name=provider.name)


def page_lang():
    """The language of the page a one-time address is made on; "" for the API, which speaks English to every caller and says
    nothing of who opens it."""
    return "" if core.in_api() else core.lang()


def link(account, provider_id, login=""):
    """An account linked to a person of a service. A directory's is the person of login, linked at once: {"person": their name};
    at a service with a page of its own only the person can say who they are: {"url", "expires"}, a one-time address for them."""
    row = auth.account_find(account)
    if not row:
        raise refusal(SignInError("no_account", login=account))
    provider, account = found(provider_id), row["name"]
    out = done(lambda con: owner.link(con, provider, account, login, this_pc.site_url(), core.ADMIN_USER, page_lang()), name=provider.name)
    changed("accounts_page:sso_link", f"{account}, {provider.name}")
    return out


def unlink(account, provider_id):
    """An account's person at a service taken off it: the service's name."""
    row = auth.account_find(account)
    if not row:
        raise refusal(SignInError("no_account", login=account))
    provider = found(provider_id)
    if not done(lambda con: links.unlink(con, provider_id, row["name"]), name=provider.name):
        raise Refused(409, "already_so", message=f"The account “{row['name']}” is not linked to {provider.name}.")
    changed("accounts_page:sso_unlink", f"{row['name']}, {provider.name}")
    return provider.name


def no_password(row):
    """Whether an account has no password of its own: it was made at a first sign-in through a service."""
    return mapping.is_external(row["pass"])
