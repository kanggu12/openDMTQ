"""From a provider's person to an account here: what the provider says of them (Person), the rights the owner's rules give
(role_of), the ID a new account gets (id_base, free_id), and the account itself (settle).

The rules are read in their order and the first that fits decides; the default stands for everyone none fits:

    {"rules": [{"group": "opendmtq-admins", "role": "admin"},
               {"claim": "roles", "has": "admin", "role": "admin"},
               {"group": "players", "role": "player"}],
     "default": "refuse"}

A rule's group is the whole of what a provider calls one: its name (opendmtq-admins), its path (/staff/opendmtq-admins) or its
place in a directory (cn=opendmtq-admins,ou=groups,dc=example,dc=com). A name alone is a path with nothing before it, or the
one group of that name in a directory: whoever may make groups somewhere else there makes no admin with one called alike.

Where the rules name admins, every sign-in gives or takes the rights, and what is given ends RIGHTS_LAST seconds after the
person's last sign-in through the provider: someone who is switched off there never comes back to have them taken. A provider
whose rules name no admin leaves an account's admin rights as the Accounts page gives them: the owner makes someone an admin
there, and their next sign-in does not undo it."""

import re
import secrets
import time
import unicodedata

from . import links
from .errors import SignInError

# An account's ID as the site and the admin pages take one (admin/auth.py ACCOUNT_NAME).
ID_LEAST, ID_MOST = 3, 20

# How a provider's own account's pass column begins: no password (both checkers take only pbkdf2_sha256$...), and still what
# the site's cookie and the admin session are made with, so that a new one ends every session of the account.
EXTERNAL = "external:"

# How long the admin rights last that the rules gave: thirty days from the person's last sign-in through the provider.
RIGHTS_LAST = 30 * 86400

# How often a sign-in begins again when another one changed what it had just read (a crowd of new people of one name).
AGAIN = 20

# The longest lasting id a person may have: what the links' column takes.
SUBJECT_MOST = 255

# A place in a directory: an attribute and its value, then the rest.
PLACE = re.compile(r"[A-Za-z][A-Za-z0-9.-]*\s*=\s*((?:[^,\\]|\\.)+)")

# The claims a person's login is looked for in, where the owner named none (AD FS and Entra ID give upn, others the first).
LOGIN_CLAIMS = ("preferred_username", "upn", "unique_name", "nickname")


def plain_text(said):
    """What a provider calls someone, as every page and every database can have it: without control characters and halves of a
    letter."""
    return "".join(c for c in said if unicodedata.category(c) not in ("Cc", "Cs"))


def is_subject(said):
    """Whether a provider's lasting id of a person is one that every database keeps as it is: cut or changed, two people could
    become one."""
    return isinstance(said, str) and 0 < len(said) <= SUBJECT_MOST and plain_text(said) == said


class Person:
    """Who a provider says signed in. subject: its lasting id of theirs; login: what they sign in with there; name: what they
    are called; email: their address ("" for any of the three it did not say); groups: their groups' names, paths or places,
    as it gave them; claims: the ID token's and the userinfo's claims, or a directory entry's attributes, for the rules; cut:
    there are more groups than it gave; named: the rules' bare names that a directory says are groups of theirs."""

    def __init__(self, subject, login="", name="", email="", groups=(), claims=None, cut=False, named=()):
        self.subject = subject
        self.login = plain_text(login)
        self.name = plain_text(name)
        self.email = plain_text(email)
        self.groups = [plain_text(g) for g in groups]
        self.claims = dict(claims or {})
        self.cut = cut
        self.named = set(named)

    @property
    def who(self):
        """The person in a record or on a page: their login there, else their address, name or subject."""
        return self.login or self.email or self.name or self.subject


def claim(claims, name):
    """A claim's value by its name: the claim of that whole name, else a dot goes into an object (realm_access.roles); None
    for none. A whole name first: a claim may be named by an address, which has dots of its own."""
    if name in claims:
        return claims[name]
    here = claims
    for part in name.split("."):
        if not isinstance(here, dict) or part not in here:
            return None
        here = here[part]
    return here


def as_list(value):
    """A claim's value as a list of texts: a list as it is, one value alone, nothing for none. An object is no list."""
    if value is None or isinstance(value, dict):
        return []
    if not isinstance(value, (list, tuple)):
        value = [value]
    # A yes or no as a rule names it; a number as its digits.
    return [("true" if v is True else "false" if v is False else str(v)) for v in value if isinstance(v, (str, int, float))]


def oidc_person(settings, claims):
    """The Person of an ID token's claims (with the userinfo's beside them), as a provider's settings say where each is."""
    named = settings.get("claim_login") or ""
    email = str(claims.get("email") or "")
    login = next((str(v) for v in (claim(claims, n) for n in ([named] if named else LOGIN_CLAIMS)) if v not in (None, "")), "")
    groups = claim(claims, settings["claim_groups"]) if settings.get("claim_groups") else None
    if isinstance(groups, dict):
        # Zitadel names a person's roles as an object's own names, with what each was given by behind it: {"players": {"4023…": "example.com"}}.
        # One with nothing behind it is not given.
        groups = [name for name, by in groups.items() if by]
    groups = as_list(groups)
    return Person(str(claims.get("sub") or ""), login or email, str(claims.get("name") or ""), email, groups, claims)


def group_fits(wanted, group):
    """Whether a person's group is the one a rule names: the whole of it, a path at the top with its slash or without, a place in
    a directory in any spelling of it. Another branch's group of the same name is another group. A directory's names are the
    same in any letter case; a path's are not."""
    wanted, group = wanted.strip(), group.strip()
    if wanted == group or "/" + wanted == group:
        return True
    return is_place(wanted) and is_place(group) and tidy(wanted) == tidy(group)


def is_place(name):
    """Whether a rule's group is a place in a directory (cn=admins,ou=groups,dc=example,dc=com), no name alone."""
    return PLACE.match(name.strip()) is not None


def own_name(place):
    """The name in a place's first part: a comma in it is written with a backslash."""
    found = PLACE.match(place.strip())
    return re.sub(r"\\(.)", r"\1", found.group(1)).strip() if found else place


def tidy(dn):
    """A place in one spelling, to tell whether two are the same: no spaces around its signs, no capitals."""
    return re.sub(r"\s*([,=])\s*", r"\1", dn).casefold()


def role_of(rules, person):
    """What the rules make of a person: "admin", "player" or "refuse". Raises groups_cut where a rule names a group and the
    provider did not give all of theirs: whether it fits is not known then, nor what comes after it."""
    for rule in rules.get("rules") or []:
        if "group" in rule:
            fits = rule["group"] in person.named or any(group_fits(rule["group"], g) for g in person.groups)
            if not fits and person.cut:
                raise SignInError("groups_cut", login=person.who, group=rule["group"])
        else:
            fits = rule["has"] in as_list(claim(person.claims, rule["claim"]))
        if fits:
            return rule["role"]
    return rules.get("default") or "player"


def rules_give_admin(rules):
    """Whether the rules say who has admin rights: an account's are set from them at every sign-in then, and left as they are
    otherwise."""
    return any(rule.get("role") == "admin" for rule in rules.get("rules") or [])


def id_base(person):
    """The ID a person's account would best have here, before it is known to be free: their login without a domain
    (sena@example.com, EXAMPLE\\sena), else their address' first part or their name, kept to the characters an ID may have;
    "player" for someone none of whose names has any (a name in Hangul alone)."""
    for text in (person.login, person.email, person.name):
        text = text.rsplit("\\", 1)[-1].split("@", 1)[0]
        # A space or another sign between two parts becomes one dash; what is at the ends goes.
        made = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")[:ID_MOST].rstrip("-._")
        if len(made) >= ID_LEAST:
            return made
        if made and re.search(r"[A-Za-z0-9]", made):
            # Too short for an ID here (jk): with what it is.
            return f"player-{made}"
    return "player"


def free_id(base, taken):
    """base, or base-2, base-3... for the first that taken(id) is not true of, kept to an ID's length. Raises SignInError
    no_free_id when a thousand are taken."""
    if not taken(base):
        return base
    for n in range(2, 1000):
        end = f"-{n}"
        made = base[:ID_MOST - len(end)].rstrip("-._") + end
        if not taken(made):
            return made
    raise SignInError("no_free_id", login=base)


def external_pass():
    """A new pass column for an account that signs in through a provider alone: no password, and no two alike."""
    return EXTERNAL + secrets.token_hex(24)


def is_external(stored):
    """Whether an account's pass column is no password but a provider's marker: such an ID's typed password goes to the
    directories."""
    return str(stored or "").startswith(EXTERNAL)


class Settled:
    """What a provider's person came to here. account: the account's ID as its row has it; admin: its rights now; made: True
    where this sign-in made it."""

    def __init__(self, account, admin, made=False):
        self.account = account
        self.admin = admin
        self.made = made


def settle(db, provider, person, owner="", door=""):
    """The account of a provider's person for a sign-in: the one linked to them, or a new one where the provider makes
    accounts; its admin rights set from the rules where they say who has them; the sign-in noted on the link and the account
    (signed_in_at). One transaction under the account's guard (site-user:<account>). owner: the owner's ID, which no account
    may have in any letter case. door: where they sign in; the admin pages ("admin") take nobody without admin rights, and
    make no account for one. Raises SignInError rules_refuse (an account linked to them then has its sessions ended, and its
    admin rights where the rules say who has them), no_account, owners_id, account_off, not_admin, no_free_id or
    provider_gone."""
    role = role_of(provider.rules, person)
    for _ in range(AGAIN):
        account = links.account_of(db, provider.id, person.subject)
        if account is not None:
            came = db.write("site-user:" + account, lambda tx: _linked(tx, provider, person, account, role, door, owner))
        elif role == "refuse":
            raise SignInError("rules_refuse", login=person.who)
        elif not provider.make_accounts:
            raise SignInError("no_account", login=person.who)
        elif door == "admin" and role != "admin":
            raise SignInError("not_admin", login=person.who)
        else:
            name = free_id(id_base(person), lambda one: one.casefold() == owner.casefold() or is_taken(db, one))
            came = db.write("site-user:" + name, lambda tx: _made(tx, provider, person, name, role))
        if isinstance(came, str):
            raise SignInError(came, login=person.who, **({"account": account} if came == "owners_id" else {}))
        if came is not None:
            return came
    # Twenty times someone was there first: as good as none free.
    raise SignInError("no_free_id", login=person.who)


def is_taken(db, name):
    """Whether an account has that ID, in any letter case."""
    return db.value("SELECT 1 FROM SiteUser WHERE name = ?", (name,)) is not None


def _linked(tx, provider, person, account, role, door, owner):
    """The sign-in of a person who has an account, inside its guard: Settled, the reason they may not come in, or None where
    the link or the account changed since they were read."""
    if tx.value("SELECT 1 FROM IdentityProvider WHERE id = ?", (provider.id,)) is None:
        return "provider_gone"
    if links.account_of(tx, provider.id, person.subject) != account:
        return None
    row = tx.row("SELECT name, pass, admin, off, admin_until, admin_by FROM SiteUser WHERE name = ?", (account,))
    if row is None:
        # The account is gone and its link stayed: the person is a new one.
        links.unlink(tx, provider.id, account)
        return None
    name, kept, admin, off, until, by, now = row[0], row[1], bool(row[2]), bool(row[3]), row[4], row[5], int(time.time())
    if name.casefold() == owner.casefold():
        # Made or linked before the owner took that ID: whoever signs in by it on the site is the owner.
        return "owners_id"
    if rules_give_admin(provider.rules) and not (role == "admin" and admin and until is None):
        # Given or taken away before anything else is decided: rights that are gone at the provider are gone here too, with the
        # account's sessions on the admin pages and its API tokens, which go by them. Rights that the Accounts page gave stay as
        # they are, without an end, while the rules say the same.
        had, admin = admin and (until is None or until > now or by == provider.id), role == "admin"
        if admin and not had:
            # What was made under rights that someone had to this account before is not to work again by these.
            tx.execute("DELETE FROM ApiToken WHERE owner = 0 AND admin = ?", (name,))
        tx.execute("UPDATE SiteUser SET admin = ?, admin_by = ?, admin_until = ? WHERE name = ?",
                   (int(admin), provider.id if admin else "", now + RIGHTS_LAST if admin else None, name))
    elif until is not None and (until <= now or by != provider.id):
        # Over, or given by another provider: those count for a sign-in through that one (admin/auth.py admin_by_way).
        admin = False
    if role == "refuse":
        # They may not come in any more: what they are signed in with elsewhere ends too, and the API tokens they made, whoever
        # gave them their admin rights. An account with a password of its own keeps it, as that way in is not the provider's.
        if is_external(kept):
            tx.execute("UPDATE SiteUser SET pass = ? WHERE name = ?", (external_pass(), name))
            tx.execute("DELETE FROM ApiToken WHERE owner = 0 AND admin = ?", (name,))
        return "rules_refuse"
    if off:
        return "account_off"
    if door == "admin" and not admin:
        return "not_admin"
    tx.execute("UPDATE SiteUser SET signed_in_at = ? WHERE name = ?", (now, name))
    links.seen(tx, provider.id, person.subject, person.who)
    return Settled(name, admin)


def _made(tx, provider, person, name, role):
    """A new person's account made and linked, inside its ID's guard: Settled, "provider_gone", or None where the ID or the
    person got an account since they were looked at (the same person in two tabs)."""
    if tx.value("SELECT 1 FROM IdentityProvider WHERE id = ?", (provider.id,)) is None:
        return "provider_gone"
    if links.account_of(tx, provider.id, person.subject) is not None or is_taken(tx, name):
        return None
    now = int(time.time())
    admin = role == "admin"
    # (The note is the owner's to write: the Accounts page has the service's name by the link.)
    tx.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, signed_in_at, admin_by, admin_until) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (name, external_pass(), "", int(admin), now, now, provider.id if admin else "", now + RIGHTS_LAST if admin else None))
    links.put(tx, provider.id, person.subject, name, person.who)
    links.seen(tx, provider.id, person.subject, person.who)
    return Settled(name, admin, made=True)
