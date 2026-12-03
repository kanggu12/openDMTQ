"""An OpenID Connect provider: its discovery document, the sign-in's two steps and its sign-out, with the standard library's
HTTP and PyJWT for the ID token. No page, no session and no database here but the provider's own row: handoff.py puts a
sign-in together.

Every connection: https with the certificate checked (certs.context), or http where the provider is on the server's own
network (providers.private_host); no redirect followed from one to the other, and none at all with a secret or a token in
hand; 5 s to connect and 10 s for an answer of at most 1 MB."""

import base64
import hmac
import http.client
import json
import re
import secrets as randoms
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import mapping, presets, reach
from .errors import SignInError
from .providers import private_host

# How long a discovery document and the keys are kept in this process, in seconds. A token signed with a key that is not
# among them has the keys read again at once, at most once a minute a provider.
KEEP = 3600
KEYS_AGAIN = 60

# How long a provider that answered is taken to be there, in seconds: a crowd at a door is sent on by one question. And how long
# it may take to answer one whose document is at hand, or its sign-in page the first time, where that is another server.
THERE, LEAVING, PAGE_SECONDS = 5, 4, 1

# How long it is remembered whether a client may ask for its people's groups, in seconds: one that was just given the right to has
# them soon after.
GROUPS_KEEP = 300

# The signatures a provider's ID token may have, whatever its discovery document lists: never one made with the client's
# secret (HS256...), never none.
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")
# The kind of key each takes, and the curve where that is the algorithm's.
KINDS = {"RS": "RSA", "PS": "RSA", "ES": "EC", "Ed": "OKP"}
CURVES = {"ES256": ("P-256",), "ES384": ("P-384",), "ES512": ("P-521",), "EdDSA": ("Ed25519", "Ed448")}
# An RSA key shorter than this is nobody's who signs people in: 2048 bits are what every provider makes at the least.
RSA_BYTES = 256

# How far the two clocks may be apart, in seconds.
LEEWAY = 90

# The latest moment a token may name: the year 33658, and no infinity.
TIME_MOST = 10 ** 12

# What an answer that is not what it should be raises where its parts are used.
ODD = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)

CONNECT_SECONDS = 5
ANSWER_SECONDS = 10
# The most of an answer that is read, and the longest a code, a state and an issuer that come with a browser may be.
MOST = 1024 * 1024
LONGEST = 4096
# A provider's own short code for an error (RFC 6749): anything else of its answer stays out of the record and the pages.
CODE = re.compile(r"[A-Za-z0-9_.-]{1,60}\Z")

# The scope by which many name a person's groups, as their claim is called.
GROUPS = "groups"

# What was read of each provider, by its id: {"of": the settings it was read with, "document", "at", "keys", "keys_at", "answered":
# when it last did, "page": whether its sign-in page answers this server where that is another one than the document's (None for
# the same one, or not known yet), "groups": whether the client may ask for the scope of that name (None for not known) and
# "groups_at"}.
_kept = {}
_kept_lock = threading.Lock()


# ------------------------------------------------------------------------------------------------ one question

class _Http(http.client.HTTPConnection):
    """The standard library's HTTP on a connection that ends (reach.connect)."""

    until = None
    # What the connection was, for the test's lines ("ms", "version", "subject"), or None where nobody asks.
    seen = None

    def connect(self):
        """Connected, and through an owner's web proxy where the environment names one."""
        began = time.monotonic()
        self.sock = reach.connect(self.host, self.port, min(self.until, reach.within(CONNECT_SECONDS)))
        self.sock.until = self.until
        if self.seen is not None:
            self.seen.setdefault("ms", max(1, round(1000 * (time.monotonic() - began))))
        if self._tunnel_host:
            self._tunnel()


class _Https(_Http):
    """The same, encrypted, the certificate checked for the provider's own name."""

    default_port = http.client.HTTPS_PORT
    context = None
    # Whether the encryption stood: what ended it after that was not the encryption's own failure.
    stood = False

    def _way(self):
        """How reach.secure() is asked for it: the connection of plain HTTP, the authorities, the name and the address."""
        def dial():
            """One connection, as plain HTTP has it."""
            super(_Https, self).connect()
            return self.sock

        host = self._tunnel_host or self.host
        return dial, self.context, host, reach.at_of(host, self._tunnel_port or self.port)

    def connect(self):
        """Connected, then TLS begun."""
        self.sock = reach.secure(*self._way())
        self.stood = True
        if self.seen is not None:
            self.seen.update(version=self.sock.version(), subject=reach.subject_of(self.sock))


class _Asks(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    """urllib's two handlers with the connections above."""

    def __init__(self, context, until, seen):
        # The common part of the two alone: the second one's own would make a TLS context that nothing here uses.
        urllib.request.AbstractHTTPHandler.__init__(self)
        self.context_of, self.until, self.seen = context, until, seen
        # The newest connection, for what is asked of it once it was cut.
        self.made = None

    def _open(self, kind, request):
        """One request on one connection of its own."""
        def make(host, **kw):
            """The connection as urllib asks for it."""
            kw.pop("context", None)
            made = kind(host, timeout=kw.get("timeout", ANSWER_SECONDS))
            made.until, made.seen = self.until, self.seen
            if kind is _Https:
                made.context = self.context_of()
            self.made = made
            return made

        return self.do_open(make, request)

    def http_open(self, request):
        """Unencrypted, on the server's own network alone (fetch() has looked)."""
        return self._open(_Http, request)

    def https_open(self, request):
        """Encrypted."""
        return self._open(_Https, request)

    def asks_who(self):
        """Whether the newest connection, cut before its answer, was cut for want of a client certificate: the SignInError for
        it, or None."""
        return reach.asks_who(*self.made._way()) if isinstance(self.made, _Https) and self.made.stood else None


class _Follows(urllib.request.HTTPRedirectHandler):
    """The few redirects that are followed: a document or a key list that moved, to an address that it could have named itself
    (_may_name())."""

    max_redirections = 3
    max_repeats = 2

    def redirect_request(self, request, fp, code, message, headers, new):
        """The next request, or None: the redirect itself is then the answer."""
        if request.get_method() != "GET" or request.has_header("Authorization") or not request.follow:
            return None
        if not _may_name(request.full_url, new):
            return None
        made = super().redirect_request(request, fp, code, message, headers, new)
        if made is not None:
            made.follow = True
        return made


def _may_ask(url):
    """Whether an address is one this server asks: https, or http on its own network."""
    try:
        at = urllib.parse.urlsplit(url)
        host, _ = at.hostname, at.port
    except ValueError:
        return False
    return bool(host) and not at.username and (at.scheme == "https" or (at.scheme == "http" and private_host(host)))


def _may_name(issuer, url, asked=True):
    """Whether a provider's document may name an address: https; http only from an issuer that is on the server's own network
    without https itself, and for what this server asks there (asked) on that very host, so that no document makes it ask another
    one, or sends it the client's secret in clear."""
    if not isinstance(url, str) or not url.isascii() or not url.isprintable() or not _may_ask(url):
        return False
    here, there = urllib.parse.urlsplit(issuer), urllib.parse.urlsplit(url)
    return there.scheme == "https" or (here.scheme == "http" and (not asked or here.hostname == there.hostname))


def asks_there(provider, url):
    """Whether this server itself asks an address of the provider's document that a browser is sent to (its sign-in page, its
    sign-out), to see what it answers. One that it does not ask is the browser's alone."""
    return _may_name(provider.settings["issuer"], url)


def ask(provider, db, url, form=None, headers=None, follow=False, until=None, seen=None):
    """One question to the provider: (the status, its headers, the body as bytes). form: what a POST sends. follow: a redirect
    followed (a GET without a secret). seen: a dict that is told how long the connection took and what its encryption is.
    Raises SignInError: the reaching ones, not_oidc for an address that is none or an answer that is too large."""
    until = until or reach.within(ANSWER_SECONDS)
    host, port = host_port(url)
    if not _may_ask(url):
        raise SignInError("not_oidc", address=reach.at_of(host, port), detail=url[:200])
    at = reach.at_of(host, port)
    request = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode("ascii") if form is not None else None,
                                     headers={"Accept": "application/json", "User-Agent": "OpenDMTQ", **(headers or {})})
    request.follow = follow
    asks = _Asks(lambda: reach.context_of(provider, db), until, seen)
    opener = urllib.request.build_opener(asks, _Follows())
    began = time.monotonic()
    try:
        try:
            answer = opener.open(request, timeout=ANSWER_SECONDS)
        except urllib.error.HTTPError as e:
            # A refusal or a redirect is an answer too.
            answer = e
        with answer:
            body = answer.read(MOST + 1)
            if len(body) > MOST:
                raise SignInError("not_oidc", address=at, detail="more than 1 MB")
            return answer.status, answer.headers, body
    except SignInError:
        raise
    except (OSError, http.client.HTTPException, ValueError) as e:
        error = _stopped(e, at, began)
        raise (asks.asks_who() if error.why == "no_answer" else None) or error from e


def host_port(url):
    """An address' host and port, whatever it is."""
    try:
        at = urllib.parse.urlsplit(url)
        return at.hostname or url[:100], at.port or (80 if at.scheme == "http" else 443)
    except ValueError:
        return url[:100], 443


def _stopped(e, at, began):
    """Why a question got no answer, of what the library raised."""
    inner = e.reason if isinstance(e, urllib.error.URLError) and isinstance(e.reason, Exception) else e
    if isinstance(inner, SignInError):
        return inner
    seconds = max(1, round(time.monotonic() - began))
    if isinstance(inner, TimeoutError):
        return SignInError("timeout", address=at, seconds=seconds)
    if isinstance(inner, OSError):
        error = reach.tls_error(inner, at, seconds=seconds)
        # A word about a client certificate comes with the first read; anything else here is a connection that was cut.
        return error if error.why.startswith("client_cert") else SignInError("no_answer", address=at)
    if isinstance(inner, http.client.HTTPException):
        # It answered, and not as a web server does.
        return SignInError("not_oidc", address=at, detail=type(inner).__name__)
    return SignInError("no_answer", address=at)


def _refused_certificate(status, body, at):
    """A web server that asks for a client certificate over HTTP, not over TLS (nginx, by its own page of 400)."""
    words = body[:4096].lower()
    if status == 400 and b"no required ssl certificate" in words:
        raise SignInError("client_cert_needed", address=at)
    if status == 400 and b"ssl certificate error" in words:
        raise SignInError("client_cert_refused", address=at)


def _json(body):
    """An answer's JSON object, or None for anything else."""
    try:
        value = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        # (The second for lists in lists without end.)
        return None
    return value if isinstance(value, dict) else None


def _listed(document, name, otherwise):
    """A list of the document's, otherwise where it has none of that name or something else there."""
    said = document.get(name)
    return said if isinstance(said, list) else otherwise


# ------------------------------------------------------------------------------------------------ what it says of itself

def _entry(provider):
    """What is kept of the provider, made anew when a setting it was read with changed."""
    of = tuple(provider.settings[name] for name in ("issuer", "ca", "client_cert", "client_id"))
    with _kept_lock:
        here = _kept.get(provider.id)
        if here is None or here["of"] != of:
            here = _kept[provider.id] = {"of": of, "document": None, "at": 0.0, "keys": None, "keys_at": 0.0, "answered": None, "page": None,
                                          "groups": None, "groups_at": 0.0}
        return here


def _known(provider):
    """Whether the provider's document is at hand: read within the hour."""
    kept = _entry(provider)
    return kept["document"] is not None and time.monotonic() - kept["at"] < KEEP


def forget(provider_id):
    """What was read of a provider gone from here: it was removed, or was one that is not kept."""
    with _kept_lock:
        _kept.pop(provider_id, None)


def document_url(issuer):
    """Where an issuer's discovery document is."""
    return issuer.rstrip("/") + "/.well-known/openid-configuration"


def discover(provider, db=None, fresh=False, until=None, seen=None):
    """The provider's discovery document as a dict, read from its issuer (<issuer>/.well-known/openid-configuration) or kept
    from at most an hour ago (fresh: read now), its issuer the one the settings name, letter for letter. Raises SignInError:
    the reaching ones, not_oidc, issuer_differs, issuer_shared, no_code_flow."""
    kept = _entry(provider)
    if _known(provider) and not fresh:
        return kept["document"]
    issuer = provider.settings["issuer"]
    url = document_url(issuer)
    at = reach.at_of(*host_port(url))
    status, _, body = ask(provider, db, url, follow=True, until=until, seen=seen)
    _refused_certificate(status, body, at)
    said = _json(body) if status == 200 else None
    if said is None:
        # The whole address: its path is what was typed wrong, where its server answers.
        raise SignInError("not_oidc", address=issuer, detail=f"HTTP {status}" if status != 200 else "no JSON")
    named = said.get("issuer")
    if not isinstance(named, str) or not named:
        raise SignInError("not_oidc", address=issuer, detail="no issuer")
    if "{" in named:
        # https://login.microsoftonline.com/{tenantid}/v2.0: the address of every organisation.
        raise SignInError("issuer_shared", issuer=issuer)
    if named != issuer:
        raise SignInError("issuer_differs", given=issuer, named=named[:300])
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"):
        # Where people, the client's secret, the keys and what stands for a person go. (Not every provider has the last one.)
        if not (said.get(name) is None and name == "userinfo_endpoint") \
                and not _may_name(issuer, said.get(name), asked=name != "authorization_endpoint"):
            raise SignInError("not_oidc", address=at, detail=name)
    if "code" not in _listed(said, "response_types_supported", ["code"]) \
            or "authorization_code" not in _listed(said, "grant_types_supported", ["authorization_code"]):
        raise SignInError("no_code_flow")
    kept["document"], kept["at"] = said, time.monotonic()
    return said


def _fits(key, algorithm):
    """Whether a published key can have signed with an algorithm of ALGORITHMS."""
    if key.get("kty") != KINDS[algorithm[:2]] or key.get("use", "sig") != "sig" or key.get("alg", algorithm) != algorithm:
        return False
    if key["kty"] == "RSA":
        # The length of its modulus, base64url without padding.
        return isinstance(key.get("n"), str) and len(key["n"]) * 3 // 4 >= RSA_BYTES
    return key.get("crv") in CURVES[algorithm]


def keys(provider, db=None, fresh=False, until=None):
    """The keys the provider signs with, as it publishes them: the ones an algorithm of ALGORITHMS takes. Raises SignInError:
    the reaching ones, no_keys."""
    kept = _entry(provider)
    if kept["keys"] is not None and not fresh and time.monotonic() - kept["keys_at"] < KEEP:
        return kept["keys"]
    url = discover(provider, db, until=until)["jwks_uri"]
    at = reach.at_of(*host_port(url))
    status, _, body = ask(provider, db, url, follow=True, until=until)
    said = (_json(body) or {}).get("keys") if status == 200 else None
    found = [k for k in said if isinstance(k, dict) and any(_fits(k, a) for a in ALGORITHMS)] if isinstance(said, list) else []
    if not found:
        raise SignInError("no_keys", address=at)
    kept["keys"], kept["keys_at"] = found, time.monotonic()
    return found


def algorithms(document):
    """The signatures a provider says it makes that this server takes."""
    said = document.get("id_token_signing_alg_values_supported")
    return [a for a in ALGORITHMS if a in said] if isinstance(said, list) else list(ALGORITHMS)


# ------------------------------------------------------------------------------------------------ the sign-in

def discover_for_sign_in(provider, db):
    """The document for a sign-in: the one at hand, else read through the provider's gate, so that one that hangs holds no more
    than a few of the service's threads (reach.py). Raises what discover() raises."""
    if _known(provider):
        return _entry(provider)["document"]
    return _through(provider, None, lambda until: discover(provider, db, until=until))


def _there(kept):
    """Whether the provider answered just now."""
    return kept["document"] is not None and kept["answered"] is not None and time.monotonic() - kept["answered"] < THERE


def ready(provider, db):
    """The document for a browser that is about to be sent to the provider, which answered just now or does to this question: the
    document asked for again, and its sign-in page where that is another server. One that is away is said on this server's own
    page then, and not by the browser's. Raises what discover() raises."""
    kept = _entry(provider)

    def look(until):
        """Asked, unless another visitor's question was answered while this one waited for the gate."""
        if _there(kept):
            return
        at_hand = _known(provider)
        try:
            discover(provider, db, fresh=True, until=until)
        except SignInError as e:
            # Too many questions (a whole event behind one address) is an answer too.
            if not at_hand or e.values.get("detail") != "HTTP 429":
                raise
        _page(provider, db, kept, until)
        kept["answered"] = time.monotonic()

    if not _there(kept):
        _through(provider, reach.within(LEAVING) if _known(provider) else None, look)
    return kept["document"]


def _page(provider, db, kept, until):
    """The sign-in page asked where it is another server than the document's. It is the browser that goes there, and this server may
    have no way to it: one that did not answer it the first time is not asked again."""
    url, issuer = kept["document"]["authorization_endpoint"], provider.settings["issuer"]
    if host_port(url) == host_port(issuer) or kept["page"] is False or not asks_there(provider, url):
        return
    known, error = kept["page"], None
    try:
        status, _, _ = ask(provider, db, url, until=until if known else min(until, reach.within(PAGE_SECONDS)))
        if status in (502, 503, 504):
            # A proxy with nothing behind it.
            error = SignInError("no_answer", address=reach.at_of(*host_port(url)))
    except SignInError as e:
        error = e
    if known is None:
        kept["page"] = error is None
    elif error is not None and error.why in ("no_answer", "timeout", "name_unknown"):
        raise error


def authorize_url(db, provider, flow, other=False):
    """Where a browser goes to sign in: the provider's authorization address with the client's ID, the scopes, the flow's
    return address, state, nonce and S256 challenge. other: for someone who wants another account than the one the provider
    knows their browser by. Raises what discover() raises."""
    said = discover_for_sign_in(provider, db)
    url = address_for(provider, said, flow, asks_groups(provider, db, said, flow.return_url))
    return _with(url, {"prompt": _asking(provider, said)}) if other else url


def asks_groups(provider, db, document, return_url):
    """Whether a sign-in asks for the scope "groups" too, though the settings do not name it: many name a person's groups only to a
    client that asks for them so (Authelia, Dex, Kanidm). Some refuse the whole sign-in over a scope that the client was not given
    (Keycloak, Authelia), so a sign-in without a person is begun with it first, and its answer remembered. Raises SignInError where
    that is not answered and never was: without it, somebody would be told that they are in none of their groups."""
    s, kept = provider.settings, _entry(provider)
    if (s["preset"], s["scopes"], s["claim_groups"]) != ("oidc", presets.SCOPES, GROUPS) or GROUPS not in _listed(document, "scopes_supported", []):
        # Another service's own scopes are known, and what an owner typed is what is asked for.
        return False
    if kept["page"] is False or not asks_there(provider, document["authorization_endpoint"]):
        # A sign-in page that this server cannot ask, or does not.
        return False

    def known():
        """Whether it was answered in the last minutes."""
        return kept["groups"] is not None and time.monotonic() - kept["groups_at"] < GROUPS_KEEP

    def look(until):
        """Asked, unless another visitor's question was answered while this one waited for the gate."""
        if known():
            return
        url = address_for(provider, document, Nobody(return_url), True)
        status, headers, _ = ask(provider, db, url, headers={"Accept": "text/html"}, until=until)
        error = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers.get("Location") or "").query)).get("error")
        # (Refused for something else, which the person's own browser is about to be told, it says nothing of the scope.)
        if status < 400 and error in (None, "invalid_scope"):
            kept.update(groups=error is None, groups_at=time.monotonic())

    if not known():
        try:
            _through(provider, reach.within(LEAVING), look)
        except SignInError:
            if kept["groups"] is None:
                raise
    return bool(kept["groups"])


class Nobody:
    """A sign-in's values, of one that nobody comes back from."""

    def __init__(self, return_url):
        self.return_url = return_url
        self.state, self.nonce, self.challenge = (randoms.token_urlsafe(32) for _ in range(3))


def _asking(provider, document):
    """The word that has a provider ask who signs in: its list of accounts where it says that it has one (Google and Entra ID do not
    say it), else its form for the password, from which a person gets to another account. A word that it does not know would be
    passed over, and the same account come back."""
    has = provider.settings["preset"] in ("google", "entra") or provider.settings["issuer"] == presets.GOOGLE
    return "select_account" if has or "select_account" in _listed(document, "prompt_values_supported", []) else "login"


def address_for(provider, document, flow, groups=False):
    """The authorization address of a document with a flow's values. groups: with the scope of that name beside the settings' own."""
    return _with(document["authorization_endpoint"], {
        "response_type": "code", "client_id": provider.settings["client_id"], "redirect_uri": flow.return_url,
        "scope": provider.settings["scopes"] + (" " + GROUPS if groups else ""), "state": flow.state, "nonce": flow.nonce, "code_challenge": flow.challenge,
        "code_challenge_method": "S256"})


def _through(provider, until, work):
    """work(until) through the provider's gate (reach.pass_through)."""
    until = until or reach.within(ANSWER_SECONDS)
    at = reach.at_of(*host_port(provider.settings["issuer"]))

    def looked():
        """The work, and an answer whose parts are something else than they can be told as one: it has its line in the record."""
        kept = _entry(provider)
        try:
            done = work(until)
        except ODD as e:
            raise SignInError("not_oidc", address=at, detail=type(e).__name__) from e
        except SignInError as e:
            if e.outcome == "down":
                kept["answered"] = None
            raise
        if not kept["page"]:
            # (A sign-in page that is another server was not asked by it.)
            kept["answered"] = time.monotonic()
        return done

    return reach.pass_through(provider, at, until, looked)


def _with(url, values):
    """An address with values added to the query it has."""
    at = urllib.parse.urlsplit(url)
    query = at.query + ("&" if at.query else "") + urllib.parse.urlencode(values)
    return urllib.parse.urlunsplit((at.scheme, at.netloc, at.path, query, ""))


def exchange(provider, db, document, code, return_url, verifier, until=None):
    """A code exchanged at the provider's token address: the answer's JSON. Raises SignInError: the reaching ones, secret_*,
    client_wrong, code_refused, return_refused, provider_error, token_bad."""
    client, secret = provider.settings["client_id"], provider.secret_or_empty(db, "client_secret")
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": return_url, "code_verifier": verifier}
    headers = {}
    ways = _listed(document, "token_endpoint_auth_methods_supported", None) or ["client_secret_basic"]
    if not secret:
        # A client without a secret: the verifier alone says that the code is ours.
        form["client_id"] = client
    elif "client_secret_basic" in ways or "client_secret_post" not in ways:
        # Both parts as a form has them, before they are joined (RFC 6749 2.3.1): a colon or a percent sign in a secret stays one.
        pair = f"{urllib.parse.quote_plus(client)}:{urllib.parse.quote_plus(secret)}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("ascii")).decode("ascii")
    else:
        form.update(client_id=client, client_secret=secret)
    url = document["token_endpoint"]
    at = reach.at_of(*host_port(url))
    status, _, body = ask(provider, db, url, form=form, headers=headers, until=until)
    _refused_certificate(status, body, at)
    said = _json(body)
    if status == 200 and said is not None and not said.get("error"):
        return said
    raise _token_refused(provider, status, said, at, return_url)


def _token_refused(provider, status, said, at, return_url):
    """Why a token address refused, of its own error's code. Its free text is looked at for one thing and never kept: it may
    repeat what was sent."""
    error, words = str((said or {}).get("error") or ""), str((said or {}).get("error_description") or "").lower()
    if status >= 500 or said is None:
        return SignInError("not_oidc", address=at, detail=f"HTTP {status}")
    if error in ("invalid_client", "unauthorized_client") or status == 401:
        return SignInError("client_wrong", client=provider.settings["client_id"])
    if error == "redirect_uri_mismatch" or "redirect_uri" in words or "redirect uri" in words:
        return SignInError("return_refused", return_url=return_url)
    if error == "invalid_grant":
        return SignInError("code_refused")
    return SignInError("provider_error", error=error if CODE.match(error) else f"HTTP {status}")


def check_token(provider, db, token, nonce, until=None):
    """An ID token's claims, once its signature, issuer, audience, times and nonce are right. nonce: the sign-in's own. Raises
    SignInError: the reaching ones, no_keys, no_library, token_*."""
    try:
        import jwt
    except ImportError as e:
        raise SignInError("no_library", library="PyJWT") from e
    client, issuer = provider.settings["client_id"], provider.settings["issuer"]
    if not isinstance(token, str) or not token:
        raise SignInError("token_bad", detail="no ID token")
    try:
        header = jwt.get_unverified_header(token)
    except (jwt.PyJWTError, *ODD) as e:
        raise SignInError("token_bad", detail=type(e).__name__) from e
    algorithm = header.get("alg")
    if "crit" in header:
        # A token whose maker says that something must be understood which nobody here does.
        raise SignInError("token_bad", detail="crit")
    if algorithm not in ALGORITHMS:
        # none, or a signature made with the client's secret, which is no proof that the provider made it.
        raise SignInError("token_signature")
    claims = _signed_by(provider, db, jwt, token, header.get("kid"), algorithm, until)
    now = time.time()
    if claims.get("iss") != issuer:
        # Compared here, whole: some releases of the library took a part of it.
        raise SignInError("token_issuer", given=issuer, named=str(claims.get("iss"))[:300])
    audience = claims.get("aud")
    audience = audience if isinstance(audience, list) else [audience]
    if client not in audience or (claims.get("azp", client) != client) or (len(audience) > 1 and "azp" not in claims):
        # For another client, or for several with nothing that says it was made for this one.
        raise SignInError("token_audience", client=client)
    times = {name: claims.get(name) for name in ("iat", "exp", "nbf")}
    # (Not NaN, not infinity, and no number of a thousand digits, which JSON has room for too.)
    is_time = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < TIME_MOST
    if not (is_time(times["iat"]) and is_time(times["exp"])):
        raise SignInError("token_bad", detail="exp, iat")
    begins = max(times["iat"], times["nbf"] if is_time(times["nbf"]) else times["iat"])
    if now > times["exp"] + LEEWAY or now < begins - LEEWAY:
        raise SignInError("token_time", seconds=round(abs(now - times["iat"])))
    if not hmac.compare_digest(str(claims.get("nonce") or "").encode("utf-8", "replace"), nonce.encode("ascii")):
        raise SignInError("token_nonce")
    subject = claims.get("sub")
    if not mapping.is_subject(subject):
        raise SignInError("token_bad", detail="sub")
    return claims


def _signed_by(provider, db, jwt, token, kid, algorithm, until):
    """The token's claims when one of the provider's keys made its signature: the key it names, else each that fits. The keys
    are read again where none of the kept ones did (a provider changes them when it likes), at most once a minute."""
    from jwt.algorithms import get_default_algorithms
    reader = get_default_algorithms().get(algorithm)
    if reader is None:
        raise SignInError("no_library", library="cryptography")
    entry = _entry(provider)
    for again in (False, True):
        if again and time.monotonic() - entry["keys_at"] < KEYS_AGAIN:
            break
        for key in keys(provider, db, fresh=again, until=until):
            if not _fits(key, algorithm) or (kid and key.get("kid", kid) != kid):
                continue
            try:
                # The signature alone: every claim is looked at by check_token, which says which of them was wrong.
                return jwt.decode(token, reader.from_jwk(json.dumps(key)), algorithms=[algorithm], options={
                    "verify_signature": True, "verify_exp": False, "verify_nbf": False, "verify_iat": False,
                    "verify_aud": False, "verify_iss": False})
            except jwt.InvalidSignatureError:
                continue
            except (jwt.PyJWTError, *ODD) as e:
                raise SignInError("token_bad", detail=type(e).__name__) from e
    raise SignInError("token_signature")


def _named_claims(provider):
    """The claims the settings and the rules name."""
    named = [provider.settings["claim_login"], provider.settings["claim_groups"]]
    return [n for n in named + [r["claim"] for r in provider.rules.get("rules") or [] if "claim" in r] if n]


def finish(db, provider, flow, code, until=None):
    """The Person (mapping.py) behind a code the browser came back with: the code exchanged with the client's secret and the
    flow's verifier, the ID token checked (signature, issuer, audience, times, nonce), the userinfo read where the token
    lacks a claim the settings or the rules name, its sub the same. Raises SignInError: the reaching ones, secret_*,
    client_wrong, code_refused, return_refused, token_*."""
    def work(until):
        """The whole of it on one look at the provider."""
        document = discover(provider, db, until=until)
        tokens = exchange(provider, db, document, code, flow.return_url, flow.verifier, until)
        claims = check_token(provider, db, tokens.get("id_token"), flow.nonce, until)
        lacking = [n for n in _named_claims(provider) if mapping.claim(claims, n) is None]
        if (lacking or not mapping.oidc_person(provider.settings, claims).login) and document.get("userinfo_endpoint"):
            # The token's own claims stay: they are the signed ones.
            claims = {**_userinfo(provider, db, document["userinfo_endpoint"], tokens, claims["sub"], until), **claims}
        person = mapping.oidc_person(provider.settings, claims)
        elsewhere = claims.get("_claim_names")
        # Entra ID leaves the groups out of a token for a person in more than two hundred, and names where to ask for them.
        person.cut = isinstance(elsewhere, dict) and provider.settings["claim_groups"] in elsewhere
        return person

    return _through(provider, until, work)


def _userinfo(provider, db, url, tokens, subject, until):
    """The claims of the userinfo address, when they are the same person's. A refusal there is the sign-in's: without the
    groups, a rule that keeps a group out would let its people in."""
    at = reach.at_of(*host_port(url))
    if not isinstance(tokens.get("access_token"), str):
        raise SignInError("token_bad", detail="no access token")
    status, _, body = ask(provider, db, url, headers={"Authorization": "Bearer " + tokens["access_token"]}, until=until)
    said = _json(body)
    if status != 200 or said is None:
        raise SignInError("not_oidc" if status >= 500 else "token_bad", address=at, detail=f"userinfo: HTTP {status}")
    if said.get("sub") != subject:
        raise SignInError("token_bad", detail="userinfo: sub")
    return said


def sign_out_url(db, provider, back, state=""):
    """The provider's own sign-out address for a browser that signs out here, coming back to back (a page of this server
    that is registered there), or "" where the provider has none or its setting sign_out_there is off. It names the client,
    never an ID token: none is kept after a sign-in."""
    if not provider.settings["sign_out_there"]:
        return ""
    return sign_out_address(provider, ready(provider, db), back, state)


def sign_out_address(provider, said, back, state=""):
    """The same of a document that was read: "" where it names no sign-out."""
    url = said.get("end_session_endpoint")
    if not _may_name(provider.settings["issuer"], url, asked=False):
        return ""
    return _with(url, {"client_id": provider.settings["client_id"], "post_logout_redirect_uri": back, **({"state": state} if state else {})})
