"""Whose person each account is at a provider (IdentityLink): by the provider's id and the person's subject there (OpenID
Connect's sub, a directory's lasting id), never by a name or an e-mail address, which another person can come to have. An
account may have a person at each of several providers; a person has one account. The links go with the account (the
Accounts page's delete), with the provider (providers.remove), and follow an account's new ID (MY PAGE)."""

import time

from .errors import SignInError


def account_of(db, provider_id, subject):
    """The account of a provider's person as IdentityLink names it, or None."""
    return db.value("SELECT account FROM IdentityLink WHERE provider = ? AND subject = ?", (str(provider_id), str(subject)))


def of_account(db, account):
    """The people an account is linked to: [{"provider", "subject", "name", "made_at", "last_at"}], the newest link first."""
    names = ("provider", "subject", "name", "made_at", "last_at")
    return [dict(zip(names, tuple(row))) for row in
            db.rows("SELECT provider, subject, name, made_at, last_at FROM IdentityLink WHERE account = ? "
                    "ORDER BY made_at DESC, provider", (str(account),))]


def by_account(db):
    """Every account's links, for the Accounts page's list: {the account's ID in lower case: [{"provider", "name"}]}."""
    out = {}
    for provider, account, name in db.rows("SELECT provider, account, name FROM IdentityLink ORDER BY provider, subject"):
        out.setdefault(str(account).lower(), []).append({"provider": provider, "name": name})
    return out


def last_by_login(db, login):
    """When each provider last signed in someone it calls login: {(its id, ""): the second}."""
    return {(provider, ""): at for provider, at in
            db.rows("SELECT provider, MAX(last_at) FROM IdentityLink WHERE LOWER(name) = ? AND last_at IS NOT NULL GROUP BY provider",
                    (str(login).lower(),))}


def count(db, provider_id):
    """How many accounts are linked to a provider's people."""
    return int(db.value("SELECT COUNT(*) FROM IdentityLink WHERE provider = ?", (str(provider_id),), 0) or 0)


def put(tx, provider_id, subject, account, name=""):
    """A provider's person made the account's, inside a transaction of the account's guard (site-user:<account>): the
    person's earlier account, if any, is theirs no more, and an account has one person at a provider."""
    tx.execute("DELETE FROM IdentityLink WHERE provider = ? AND (subject = ? OR account = ?)",
               (str(provider_id), str(subject), str(account)))
    tx.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES (?, ?, ?, ?, ?)",
               (str(provider_id), str(subject), str(account), str(name)[:255], int(time.time())))


def made_at(db, account):
    """When an account was made, which tells it from another that has its ID later; None for no such account."""
    return db.value("SELECT created_at FROM SiteUser WHERE name = ?", (str(account),))


def may_link(db, provider_id, subject, account, name="", since=None, owner=""):
    """Whether link() would link them now, nothing changed: the account's ID as its row has it, whatever case it was asked with.
    Raises SignInError provider_gone, no_account, owners_id, person_linked, account_linked."""
    if db.value("SELECT 1 FROM IdentityProvider WHERE id = ?", (str(provider_id),)) is None:
        raise SignInError("provider_gone")
    row = db.row("SELECT name, created_at FROM SiteUser WHERE name = ?", (str(account),))
    if row is None or (since is not None and row[1] != since):
        raise SignInError("no_account", login=name or str(account))
    here = row[0]
    if owner and here.casefold() == owner.casefold():
        raise SignInError("owners_id", login=name, account=here)
    theirs = account_of(db, provider_id, subject)
    # (A link whose account is gone is nobody's.)
    if theirs is not None and theirs.casefold() != here.casefold() and made_at(db, theirs) is not None:
        raise SignInError("person_linked", login=name, account=theirs)
    other = db.value("SELECT name FROM IdentityLink WHERE provider = ? AND account = ? AND subject <> ?",
                     (str(provider_id), here, str(subject)))
    if other is not None:
        raise SignInError("account_linked", login=other, account=here)
    return here


def link(db, provider_id, subject, account, name="", since=None, owner="", once=""):
    """A provider's person linked to an account that is there (the Accounts page's Link). Nothing is taken from anyone for it: a
    person who signs in to another account goes on doing so until that link is taken away, and so does the account's own
    person. since: when the account was made (made_at), where it was chosen a while ago; owner: the owner's ID; once: the hash of
    the one-time address this comes from ("" for none), which is used up with it. Returns what may_link() does; raises what it
    does, and ran_out."""
    def work(tx):
        """The account and the provider still there and neither linked elsewhere, then the link, under the account's guard."""
        if once:
            tx.execute("DELETE FROM ShownOnce WHERE token_hash = ?", (once,))
            if tx.changes() != 1:
                # Another sign-in used it meanwhile: an address links one person. (What is refused below leaves it as it was.)
                raise SignInError("ran_out")
        here = may_link(tx, provider_id, subject, account, name, since, owner)
        put(tx, provider_id, subject, here, name)
        return here

    return db.write("site-user:" + str(account), work)


def unlink(db, provider_id, account):
    """The account's person at a provider taken off it: True when there was one."""
    db.execute("DELETE FROM IdentityLink WHERE provider = ? AND account = ?", (str(provider_id), str(account)))
    return db.changes() > 0


def seen(db, provider_id, subject, name):
    """A person's sign-in noted on their link: when, and what the provider calls them now."""
    db.execute("UPDATE IdentityLink SET last_at = ?, name = ? WHERE provider = ? AND subject = ?",
               (int(time.time()), str(name)[:255], str(provider_id), str(subject)))
