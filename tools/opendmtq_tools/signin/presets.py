"""The providers the owner chooses from, each a preset: what it asks first, what it fills in, and what is known of it. The
page's cards, the API's answer and the command line's arguments all come from this one list, so that a person types the
fewest things and a provider that is not named here works through "oidc" or "ldap".

A preset fills settings once, when a provider is added: what is kept is the settings themselves (providers.py), with the
preset's id for the card's and the button's mark. A change of a preset in a later release changes no provider already set.

    PRESETS                       every preset, in the cards' order: dicts as asdict() gives them
    preset(id)                    one, or None
    fill(id, answers)             a provider's settings made of the preset and its first answers
    answers_of(id, settings)      the first answers again, read back from settings (to open a set provider's sheet)
"""

import re
import urllib.parse

from .errors import BadFields

# What an OpenID Connect provider is asked for: who the person is, their name and their e-mail address.
SCOPES = "openid profile email"

# Every setting of an OpenID Connect provider and what a preset leaves it at (providers.py checks them):
OIDC_SETTINGS = {
    "preset": "oidc",
    # The provider's own name for itself, letter for letter (a slash at its end is another issuer).
    "issuer": "",
    "client_id": "",
    "scopes": SCOPES,
    # The claim the name of a new account is made of; "": the first of preferred_username, upn, unique_name, nickname and
    # the e-mail address's first part that the person has.
    "claim_login": "",
    # The claim that lists the person's groups; a dot goes into an object (realm_access.roles).
    "claim_groups": "groups",
    # Signing out here goes on to the provider's own sign-out.
    "sign_out_there": False,
    # The return address the provider knows this server by, as it was registered there; "" until the first one is noted.
    "return_url": "",
    # The owner's certificate authority and client certificate: the PEM text, or a path on the server PC; "" for the system's
    # authorities and none.
    "ca": "",
    "client_cert": "",
}

# Every setting of a directory.
LDAP_SETTINGS = {
    "preset": "ldap",
    # The directory's addresses, tried in their order: ldaps://host[:636], or ldap://host[:389], which is StartTLS.
    "urls": [],
    # The account the directory is read with ("" reads it unnamed, where it lets that be).
    "bind_dn": "",
    # Where people are; "" until the test finds the directory's own.
    "base": "",
    # How a person is found by what they type ({login}, escaped).
    "filter": "(uid={login})",
    # How their groups are found: "chain" (Active Directory's in-chain rule), "memberof" (the entry's own list, followed up),
    # "search" (the groups that name the person), "auto" (memberof where the entry has it, else search).
    "groups": "auto",
    # Where groups are; "" is where people are, and for "search" the whole directory.
    "groups_base": "",
    # The group entries that name the person ({dn}, {login}, escaped), for "search".
    "groups_filter": "(|(member={dn})(uniqueMember={dn})(memberUid={login}))",
    # The attributes that hold the person's lasting id, login, name and e-mail address.
    "attr_id": "entryUUID",
    "attr_login": "uid",
    "attr_name": "cn",
    "attr_mail": "mail",
    # The wrong passwords of one person in half an hour after which the directory is not asked for them. One less than the fewest
    # a directory is usually set to lock after, for one that does not say how many that is.
    "tries": 4,
    "ca": "",
    "client_cert": "",
}

# A provider's rights when none were chosen: everyone it knows signs in as a player, and an account's admin rights are what
# the Accounts page gives it.
RULES = {"rules": [], "default": "player"}

# The presets. ask: the fields of the first step ("where it is"), each {"name", "example", "needed"}; fills: the settings
# that differ from the kind's own; https_return: it takes https return addresses only (and http at localhost); register,
# secret_at: where in the provider the return address is put and the client's secret is found, in its own menus' words;
# anyone: its accounts are the world's, not one organisation's (make_accounts starts off).
PRESETS = (
    {"id": "keycloak", "kind": "oidc", "name": "Keycloak",
     "ask": ({"name": "address", "example": "https://id.example.com", "needed": True},
             {"name": "realm", "example": "main", "needed": True}),
     "fills": {}, "https_return": False, "anyone": False,
     "register": "Clients > Settings > Valid redirect URIs", "secret_at": "Clients > Credentials > Client Secret"},
    {"id": "entra", "kind": "oidc", "name": "Microsoft Entra ID",
     "ask": ({"name": "tenant", "example": "00000000-0000-0000-0000-000000000000", "needed": True},),
     "fills": {}, "https_return": True, "anyone": False,
     "register": "App registrations > Authentication > Web > Redirect URIs",
     "secret_at": "App registrations > Certificates & secrets > Client secrets > Value"},
    {"id": "google", "kind": "oidc", "name": "Google",
     "ask": (), "fills": {"claim_groups": ""}, "https_return": True, "anyone": True,
     "register": "APIs & Services > Credentials > OAuth 2.0 Client IDs > Authorized redirect URIs",
     "secret_at": "APIs & Services > Credentials > OAuth 2.0 Client IDs"},
    {"id": "authentik", "kind": "oidc", "name": "Authentik",
     "ask": ({"name": "address", "example": "https://id.example.com", "needed": True},
             {"name": "application", "example": "opendmtq", "needed": True}),
     "fills": {}, "https_return": False, "anyone": False,
     "register": "Applications > Providers > Redirect URIs/Origins",
     "secret_at": "Applications > Providers > Client Secret"},
    {"id": "adfs", "kind": "oidc", "name": "AD FS",
     "ask": ({"name": "address", "example": "https://adfs.example.com", "needed": True},),
     # AD FS puts the claims of the access token into the ID token when it is asked for them all.
     "fills": {"scopes": SCOPES + " allatclaims", "claim_groups": "group"}, "https_return": False, "anyone": False,
     "register": "Application Groups > Server application > Redirect URI",
     "secret_at": "Application Groups > Server application > Credentials"},
    {"id": "okta", "kind": "oidc", "name": "Okta",
     "ask": ({"name": "address", "example": "https://example.okta.com", "needed": True},),
     "fills": {"scopes": SCOPES + " groups"}, "https_return": False, "anyone": False,
     "register": "Applications > General > Sign-in redirect URIs",
     "secret_at": "Applications > General > Client Credentials"},
    {"id": "oidc", "kind": "oidc", "name": "OpenID Connect",
     "ask": ({"name": "issuer", "example": "https://id.example.com", "needed": True},),
     "fills": {}, "https_return": False, "anyone": False, "register": "", "secret_at": ""},
    {"id": "ad", "kind": "ldap", "name": "Active Directory",
     "ask": ({"name": "address", "example": "dc1.corp.example", "needed": True},),
     "fills": {"filter": "(&(objectCategory=person)(objectClass=user)(|(sAMAccountName={login})(userPrincipalName={login})))",
               "groups": "chain", "attr_id": "objectGUID", "attr_login": "sAMAccountName", "attr_name": "displayName"},
     "https_return": False, "anyone": False, "register": "", "secret_at": ""},
    {"id": "openldap", "kind": "ldap", "name": "OpenLDAP",
     "ask": ({"name": "address", "example": "ldap.corp.example", "needed": True},),
     "fills": {}, "https_return": False, "anyone": False, "register": "", "secret_at": ""},
    {"id": "freeipa", "kind": "ldap", "name": "FreeIPA",
     "ask": ({"name": "address", "example": "ipa.corp.example", "needed": True},),
     # FreeIPA lists every person twice, the second time in its compat tree: people are read in one of the two alone.
     # What it has counted, and which of its policies a person has (each group may have one, stricter than the one for everyone), it
     # shows to nobody but its administrators.
     "fills": {"groups": "memberof", "attr_id": "ipaUniqueID", "attr_name": "displayName", "tries": 2},
     "https_return": False, "anyone": False, "register": "", "secret_at": ""},
    {"id": "389ds", "kind": "ldap", "name": "389 Directory Server",
     "ask": ({"name": "address", "example": "ldap.corp.example", "needed": True},),
     # Where it locks accounts it does so after three wrong passwords, unless it was told another number, and shows neither that nor
     # what it has counted to an account without the right to it.
     "fills": {"attr_id": "nsUniqueId", "tries": 2}, "https_return": False, "anyone": False, "register": "", "secret_at": ""},
    {"id": "ldap", "kind": "ldap", "name": "LDAP",
     "ask": ({"name": "address", "example": "ldap.corp.example", "needed": True},),
     "fills": {}, "https_return": False, "anyone": False, "register": "", "secret_at": ""},
)

# Where a preset's people are, in front of the directory's own name, for a base that was not typed; and its groups: in the rest of it
# are FreeIPA's second list of them (cn=compat), and roles and host groups, which may be called the same.
BASE_IN = {"freeipa": "cn=users,cn=accounts"}
GROUPS_IN = {"freeipa": "cn=groups,cn=accounts"}

# Google's one issuer.
GOOGLE = "https://accounts.google.com"
# Entra ID's issuer of one tenant, by its id: the tenant's domain names the same one only in the discovery's address.
ENTRA = "https://login.microsoftonline.com/{tenant}/v2.0"
# What stands in an application's place in the addresses that Authentik's applications share, which its provider's page lists too.
SHARED = ("authorize", "token", "userinfo", "introspect", "revoke", "device")
# A part of an address (a realm, an application, a tenant) as the providers take them.
PART = re.compile(r"[^/?#\x00-\x1f\x7f]{1,200}\Z")


def preset(preset_id):
    """One of PRESETS by its id, or None."""
    return next((p for p in PRESETS if p["id"] == preset_id), None)


def of_kind(kind):
    """The settings a provider of a kind has, each with what it is before a preset or a person fills it (a copy)."""
    made = dict(OIDC_SETTINGS if kind == "oidc" else LDAP_SETTINGS)
    # A list of the default's own would be shared by every provider.
    return {k: list(v) if isinstance(v, list) else v for k, v in made.items()}


def web_address(text):
    """An address a person typed as an address: https:// in front where none is, no slash at its end."""
    text = str(text or "").strip()
    if text and "://" not in text:
        text = "https://" + text
    return text.rstrip("/")


def ldap_url(text):
    """A directory's address as settings keep it: ldaps:// in front where a name alone was typed (dc1.corp.example,
    dc1.corp.example:636); a port of 389 typed alone is StartTLS's (ldap://)."""
    text = str(text or "").strip().rstrip("/")
    if not text or "://" in text:
        return text
    return ("ldap://" if text.endswith(":389") else "ldaps://") + text


def fill(preset_id, answers):
    """A provider's settings made of the preset preset_id and answers, what its first step asks ({"address", "realm"}...):
    the kind's own settings, the preset's, and the issuer or the directory's addresses the answers come to. Whatever else
    answers names of the kind's settings (client_id, base, ca...) is taken as it is. The address of a realm or an
    application pasted whole is as good as its parts. Raises BadFields with the answers it cannot use ("address":
    "missing"); the settings themselves are checked by providers.check_fields."""
    chosen = preset(preset_id)
    if chosen is None:
        raise BadFields({"preset": "unknown"})
    given = {k: v.strip() if isinstance(v, str) else v for k, v in dict(answers or {}).items()}
    settings = of_kind(chosen["kind"])
    settings.update(chosen["fills"])
    settings["preset"] = preset_id
    # What a person typed of the settings wins over the preset's.
    settings.update({k: v for k, v in given.items() if k in settings and k != "preset" and v not in (None, "")})
    if chosen["kind"] == "ldap":
        urls = given.get("urls") or given.get("address")
        if isinstance(urls, str):
            # Several servers of one directory, as people write them: by spaces or commas.
            urls = [u for u in re.split(r"[\s,]+", urls) if u]
        if not urls:
            raise BadFields({"address": "missing"})
        settings["urls"] = [ldap_url(u) for u in urls]
        return settings
    if given.get("issuer"):
        # Typed or pasted whole: the issuer, whatever the preset. A slash at its end may be part of it, and stays; a service's page may
        # show the address of its document in its place, and a name alone is an https address.
        issuer = re.sub(r"/\.well-known/openid-configuration/?\Z", "", given["issuer"])
        settings["issuer"] = issuer if "://" in issuer else "https://" + issuer
        return settings
    if preset_id == "google":
        settings["issuer"] = GOOGLE
        return settings
    bad = {}
    address = web_address(given.get("address"))
    if any(f["name"] == "address" for f in chosen["ask"]) and not address:
        bad["address"] = "missing"
    if preset_id == "keycloak":
        realm = given.get("realm") or ""
        # An address of a realm (its page's, its discovery's) holds the realm.
        m = re.match(r"(https?://[^?#]*?)/realms/([^/?#]+)", address)
        if m:
            address, realm = m.group(1), realm or urllib.parse.unquote(m.group(2))
        # The administration console's address is the server's, /admin with what follows it left out.
        address = re.sub(r"/admin(?:/.*)?\Z", "", address)
        if not PART.match(realm):
            bad["realm"] = "missing" if not realm else "bad_characters"
        settings["issuer"] = f"{address}/realms/{urllib.parse.quote(realm, safe='')}"
    elif preset_id == "authentik":
        application = given.get("application") or ""
        m = re.match(r"(https?://[^?#]*?)/application/o/([^/?#]+)", address)
        if m:
            shared = m.group(2) in SHARED
            address, application = m.group(1), application or ("" if shared else urllib.parse.unquote(m.group(2)))
        # The addresses of its own pages are the server's with /if/ and what follows it: /if/admin/#/core/applications.
        address = re.sub(r"/if/.*\Z", "", address)
        if not PART.match(application):
            bad["application"] = "missing" if not application else "bad_characters"
        # Authentik's issuers end with a slash, which is part of them.
        settings["issuer"] = f"{address}/application/o/{urllib.parse.quote(application, safe='')}/"
    elif preset_id == "entra":
        tenant = given.get("tenant") or ""
        m = re.match(r"https?://login\.microsoftonline\.com/([^/?#]+)", tenant)
        tenant = m.group(1) if m else tenant
        if not PART.match(tenant):
            bad["tenant"] = "missing" if not tenant else "bad_characters"
        settings["issuer"] = ENTRA.format(tenant=tenant)
    elif preset_id == "adfs":
        settings["issuer"] = address if address.endswith("/adfs") else address + "/adfs"
    elif preset_id == "okta":
        # The administration's own address (example-admin.okta.com/admin/apps) is another site's: the sign-in's is without it.
        settings["issuer"] = re.sub(r"\A(https://[^./]+?)-admin\.([^/?#]+)(?:/admin(?:[/?#].*)?)?", r"\1.\2", address)
    else:
        bad["issuer"] = "missing"
    if bad:
        raise BadFields(bad)
    return settings


def answers_of(preset_id, settings):
    """What the preset's first step was answered with, read back from a provider's settings, to open its sheet again: {} when
    they are not of the preset's form any more (the issuer is then changed as it is)."""
    issuer = str(settings.get("issuer") or "")
    if preset_id == "keycloak":
        m = re.match(r"(.+)/realms/([^/]+)\Z", issuer)
        return {"address": m.group(1), "realm": urllib.parse.unquote(m.group(2))} if m else {}
    if preset_id == "authentik":
        m = re.match(r"(.+)/application/o/([^/]+)/\Z", issuer)
        return {"address": m.group(1), "application": urllib.parse.unquote(m.group(2))} if m else {}
    if preset_id == "entra":
        m = re.match(r"https://login\.microsoftonline\.com/([^/]+)/v2\.0\Z", issuer)
        return {"tenant": m.group(1)} if m else {}
    if preset_id == "adfs":
        return {"address": issuer[:-len("/adfs")]} if issuer.endswith("/adfs") else {}
    if preset_id == "okta":
        return {"address": issuer}
    if preset_id == "google":
        return {}
    chosen = preset(preset_id)
    if chosen is not None and chosen["kind"] == "ldap":
        return {"address": " ".join(settings.get("urls") or [])}
    return {"issuer": issuer}
