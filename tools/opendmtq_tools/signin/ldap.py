"""A directory (Active Directory, OpenLDAP, FreeIPA, 389 Directory Server, any LDAP version 3 server), through ldap3: a person
found by the owner's filter with what they typed escaped, their password checked by a bind as their own entry, their groups.

Every connection is encrypted before anything is sent: LDAPS, or StartTLS on ldap://, with the certificate checked by name
(certs.context). A referral is never followed: it would take the service account's password to a server nobody named. 3 s to
connect to an address (the next of the provider's is tried then), 5 s an operation."""

CONNECT_SECONDS = 3
OPERATION_SECONDS = 5

# How far up a person's groups' own groups are followed, where the directory does not do it itself.
GROUP_DEPTH = 8


def check(db, provider, login, password):
    """The Person (mapping.py) whose login and password these are. A person not found takes the time of one that is: the
    answer and its time tell no stranger which names there are. Raises SignInError: the reaching ones, secret_*, bind_*,
    base_unknown, filter_bad, referred, no_subject, several, nobody, password_wrong, person_off, person_locked,
    password_expired. An empty password is password_wrong before anything is asked (a directory takes it for nobody at
    all, and says it signed in)."""
    raise NotImplementedError


def find(db, provider, login):
    """The Person whose login this is, with no password (the Accounts page's Link, the rules' look at who gets what). Raises
    what check() raises but the password's."""
    raise NotImplementedError


def people(db, provider, most=20):
    """The logins of the first people found where the settings look for them, and whether there are more: ([...], bool), for
    the test's line. Raises the reaching ones, bind_*, base_unknown, base_empty, filter_bad, referred."""
    raise NotImplementedError


def own_base(provider, db=None):
    """The place the directory itself says its people are in (its default naming context, with the preset's own part before
    it), for a base nobody typed; "" where it says none."""
    raise NotImplementedError
