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


def link(db, provider_id, subject, account, name=""):
    """A provider's person linked to an account that is there (the Accounts page's Link). Raises SignInError provider_gone or
    no_account."""
    def work(tx):
        """The account and the provider still there, then the link, under the account's guard."""
        if tx.value("SELECT 1 FROM IdentityProvider WHERE id = ?", (str(provider_id),)) is None:
            raise SignInError("provider_gone")
        here = tx.value("SELECT name FROM SiteUser WHERE name = ?", (str(account),))
        if here is None:
            raise SignInError("no_account", login=str(account))
        # The account's ID as its row has it, whatever case it was asked with.
        put(tx, provider_id, subject, here, name)

    db.write("site-user:" + str(account), work)


def unlink(db, provider_id, account):
    """The account's person at a provider taken off it: True when there was one."""
    db.execute("DELETE FROM IdentityLink WHERE provider = ? AND account = ?", (str(provider_id), str(account)))
    return db.changes() > 0


def seen(db, provider_id, subject, name):
    """A person's sign-in noted on their link: when, and what the provider calls them now."""
    db.execute("UPDATE IdentityLink SET last_at = ?, name = ? WHERE provider = ? AND subject = ?",
               (int(time.time()), str(name)[:255], str(provider_id), str(subject)))
