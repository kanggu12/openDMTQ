"""Signing in through a provider of the owner's own: OpenID Connect (Keycloak, Microsoft Entra ID, Google, Authentik, AD FS,
Okta and others) and LDAP directories (Active Directory, OpenLDAP, FreeIPA, 389 Directory Server), on the admin pages, the
players' site and the PC launcher, beside the server's own accounts.

    providers.py   the providers the owner set up: kept, checked, put in order (IdentityProvider)
    presets.py     the ones to choose from, each filling in what is known of it
    owner.py       what the owner says of one, in the names the page, the API and the command line share
    secrets.py     their secrets, encrypted under the server's key
    certs.py       the owner's certificate authority and client certificate for one
    oidc.py        an OpenID Connect provider asked
    ldap.py        a directory asked
    limits.py      wrong passwords at a directory, counted for the person
    mapping.py     a provider's person, the rights the rules give, their account here
    links.py       whose person each account is (IdentityLink)
    flows.py       the sign-ins under way (SignInFlow)
    events.py      what came of them (SignInEvent)
    trial.py       the test of a provider, step by step
    handoff.py     a sign-in put together, for the routes and the forms
    errors.py      every reason one of them stops, by name

The libraries (cryptography, PyJWT, ldap3) are imported where they are used: a host install updated without its new packages
runs as before, and a provider there says that its library is not installed."""

from .errors import BadFields, LinksAsked, SignInError  # noqa: F401
