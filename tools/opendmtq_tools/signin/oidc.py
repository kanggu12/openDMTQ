"""An OpenID Connect provider: its discovery document, the sign-in's two steps and its sign-out, with the standard library's
HTTP and PyJWT for the ID token. No page, no session and no database here but the provider's own row: handoff.py puts a
sign-in together.

Every connection: https with the certificate checked (certs.context), or http where the provider is on the server's own
network (providers.private_host); no redirect followed from one to the other; 5 s to connect and 10 s for an answer of at
most 1 MB."""

# How long a discovery document and the keys are kept in this process, in seconds. A token signed with a key that is not
# among them has the keys read again at once, at most once a minute a provider.
KEEP = 3600

# The signatures a provider's ID token may have, whatever its discovery document lists: never one made with the client's
# secret (HS256...), never none.
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")

# How far the two clocks may be apart, in seconds.
LEEWAY = 90


def discover(provider, db=None, fresh=False):
    """The provider's discovery document as a dict, read from its issuer (<issuer>/.well-known/openid-configuration) or kept
    from at most an hour ago (fresh: read now), its issuer the one the settings name, letter for letter. Raises SignInError:
    the reaching ones, not_oidc, issuer_differs, issuer_shared, no_code_flow."""
    raise NotImplementedError


def keys(provider, db=None, fresh=False):
    """The keys the provider signs with, by their ids (the ones an algorithm of ALGORITHMS takes). Raises SignInError: the
    reaching ones, no_keys."""
    raise NotImplementedError


def authorize_url(db, provider, flow):
    """Where a browser goes to sign in: the provider's authorization address with the client's ID, the scopes, the flow's
    return address, state, nonce and S256 challenge. Raises what discover() raises."""
    raise NotImplementedError


def finish(db, provider, flow, code):
    """The Person (mapping.py) behind a code the browser came back with: the code exchanged with the client's secret and the
    flow's verifier, the ID token checked (signature, issuer, audience, times, nonce), the userinfo read where the token
    lacks a claim the settings or the rules name, its sub the same. Raises SignInError: the reaching ones, secret_*,
    client_wrong, code_refused, return_refused, token_*."""
    raise NotImplementedError


def sign_out_url(db, provider, back):
    """The provider's own sign-out address for a browser that signs out here, coming back to back (a page of this server
    that is registered there), or "" where the provider has none or its setting sign_out_there is off. It names the client,
    never an ID token: none is kept after a sign-in."""
    raise NotImplementedError
