"""Sign-ins through providers that lie, break off or hang, and what each comes to at a door: an OpenID Connect provider made
here that signs what a test tells it to (Keycloak's own answers, which tests/signin/run.sh asks for, are its model), and
listeners that take a connection and say nothing, or something that is no LDAP. What a provider does right is proved against
real ones there."""

import base64
import contextlib
import datetime
import http.server
import json
import os
import shutil
import socket
import ssl
import struct
import tempfile
import threading
import time
import types
import unittest
import urllib.parse
from unittest import mock

from opendmtq_tools import strings
from opendmtq_tools.signin import errors, events, flows, handoff, ldap, links, mapping, oidc, owner, providers, reach, trial
from opendmtq_tools.signin.errors import SignInError
from opendmtq_tools.signin.mapping import Person

from .test_data_common import FreshDatabases

try:
    import jwt
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
    HAVE = True
except ImportError:
    HAVE = False

BASE = "http://dmtq.example.test"
RETURN = BASE + "/opendmtq/sso/callback/keycloak"


def b64(data):
    """base64url without its padding, as every part of a token is."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def number(value):
    """A key's number as a published key has it."""
    return b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


class Lying(http.server.ThreadingHTTPServer):
    """A provider on this computer that answers as Keycloak does, but for what a test changes: document and claims are laid over
    the right ones, token (a function of the code's nonce) is the whole ID token, answers replace a path's answer."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Answers)
        self.issuer = f"http://127.0.0.1:{self.server_address[1]}/realms/main"
        # Two keys of its own, one of which it publishes only after it changed its keys.
        self.keys = {"first": KEYS["rsa"], "second": KEYS["other"]}
        self.published = ["first"]
        self.document, self.claims, self.info, self.answers, self.token = {}, {}, {}, {}, None
        # The return addresses registered there; None for one that shows its sign-in page for any.
        self.registered = None
        # The scopes the client may ask for; None for any.
        self.scopes = None
        # The paths asked for, the query of each, and the forms sent.
        self.asked, self.queries, self.forms = [], [], []
        self.nonce = ""

    def jwks(self):
        """The keys it publishes."""
        return {"keys": [public_jwk(self.keys[kid], kid) for kid in self.published]}

    def whole(self, **claims):
        """The claims of a right ID token, with claims over them (None leaves one out)."""
        now = int(time.time())
        made = {"iss": self.issuer, "aud": "opendmtq", "azp": "opendmtq", "sub": "person-1", "iat": now, "exp": now + 300,
                "nonce": self.nonce, "preferred_username": "sena", "email": "sena@example.test", "name": "Sena",
                "groups": ["/players"], **self.claims, **claims}
        return {k: v for k, v in made.items() if v is not None}

    def signed(self, kid="first", algorithm="RS256", key=None, headers=None, **claims):
        """An ID token of those claims signed with one of its keys."""
        return jwt.encode(self.whole(**claims), key if key is not None else self.keys[kid], algorithm=algorithm,
                          headers={"kid": kid, **(headers or {})})


class Answers(http.server.BaseHTTPRequestHandler):
    """The answers of Lying."""

    def log_message(self, *_):
        """Nothing on the test's output."""

    def say(self, status, value, headers=()):
        """One answer: JSON for a dict or a list, else the bytes."""
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        for name, text in headers:
            self.send_header(name, text)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """The document, the keys, the userinfo, the sign-in page."""
        s, path = self.server, urllib.parse.urlsplit(self.path).path
        s.asked.append(path)
        s.queries.append(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)))
        here = s.issuer
        if path in s.answers:
            return self.say(*s.answers[path])
        if path.endswith("/.well-known/openid-configuration"):
            return self.say(200, {"issuer": here, "authorization_endpoint": here + "/auth", "token_endpoint": here + "/token",
                                  "jwks_uri": here + "/certs", "userinfo_endpoint": here + "/userinfo",
                                  "end_session_endpoint": here + "/logout", "response_types_supported": ["code"],
                                  "id_token_signing_alg_values_supported": ["RS256", "HS256", "ES256"],
                                  "authorization_response_iss_parameter_supported": True, **s.document})
        if path.endswith("/certs"):
            return self.say(200, s.jwks())
        if path.endswith("/userinfo"):
            return self.say(200, {"sub": "person-1", **s.info})
        to = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)).get("redirect_uri")
        if s.registered is not None and to not in s.registered:
            return self.say(400, b"<html>Invalid parameter: redirect_uri</html>")
        if s.scopes is not None and set(s.queries[-1].get("scope", "").split()) - set(s.scopes):
            return self.say(303, b"", [("Location", f"{to}?error=invalid_scope&state=x")])
        return self.say(200, b"<html>the sign-in page</html>")

    def do_POST(self):
        """The token address: whatever the code, the token the test asks for."""
        s = self.server
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()))
        s.forms.append((form, self.headers.get("Authorization") or ""))
        s.asked.append("/token")
        if "/token" in s.answers:
            return self.say(*s.answers["/token"])
        return self.say(200, {"access_token": "an access token", "token_type": "Bearer",
                              "id_token": s.token() if s.token else s.signed()})


def public_jwk(key, kid):
    """A private key's public half as a provider publishes it."""
    public = key.public_key()
    if isinstance(key, rsa.RSAPrivateKey):
        n = public.public_numbers()
        return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": number(n.n), "e": number(n.e)}
    if isinstance(key, ec.EllipticCurvePrivateKey):
        n, size = public.public_numbers(), (public.curve.key_size + 7) // 8
        return {"kty": "EC", "kid": kid, "use": "sig", "crv": {256: "P-256", 384: "P-384", 521: "P-521"}[public.curve.key_size],
                "x": b64(n.x.to_bytes(size, "big")), "y": b64(n.y.to_bytes(size, "big"))}
    raw = public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"kty": "OKP", "kid": kid, "use": "sig", "crv": "Ed25519", "x": b64(raw)}


KEYS = {}


def setUpModule():
    """The keys, made once: an RSA key takes a moment."""
    if HAVE:
        KEYS.update(rsa=rsa.generate_private_key(65537, 2048), other=rsa.generate_private_key(65537, 2048),
                    ec=ec.generate_private_key(ec.SECP256R1()), ed=ed25519.Ed25519PrivateKey.generate())


@contextlib.contextmanager
def silent(first=b""):
    """A listener that takes every connection, says first, and nothing after it: its port."""
    with socket.create_server(("127.0.0.1", 0), backlog=50) as listening:
        taken, ended = [], threading.Event()

        def take():
            """Each connection kept open until the end."""
            while not ended.is_set():
                with contextlib.suppress(OSError):
                    one, _ = listening.accept()
                    taken.append(one)
                    if first:
                        one.sendall(first)

        listening.settimeout(0.2)
        taking = threading.Thread(target=take, daemon=True)
        taking.start()
        try:
            yield listening.getsockname()[1]
        finally:
            ended.set()
            taking.join(5)
            for one in taken:
                one.close()


class SignedIn(FreshDatabases):
    """What the classes below share: one provider kept, and a browser's way through it."""

    def setUp(self):
        super().setUp()
        for kept in (oidc._kept, reach._gates, ldap._slow, ldap._took):
            kept.clear()

    def another(self, db):
        """Another connection to the same database."""
        from opendmtq_tools.data import db as dbm
        from .test_data_common import sqlite_settings
        if db is not self.lite:
            return self.connect()
        made = dbm.Database.connect(sqlite_settings(self.folder), "test", timed=False, schema=self.schema)
        self.addCleanup(made.close)
        return made

    def why_of(self, work, *args, **kw):
        """The reason work stops for, "" when it does not."""
        try:
            work(*args, **kw)
        except SignInError as e:
            return e.why
        return ""


@unittest.skipUnless(HAVE, "needs PyJWT and cryptography (the tools image has them)")
class OpenIdConnect(SignedIn):
    """SSO-070 to SSO-079, SSO-006 to SSO-009: an OpenID Connect provider's answers, right and wrong."""

    def setUp(self):
        super().setUp()
        self.there = Lying()
        threading.Thread(target=self.there.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.there.server_close)
        self.addCleanup(self.there.shutdown)
        self.db = self.lite

    def provider(self, db=None, **more):
        """The provider kept, switched on."""
        settings = {"preset": "keycloak", "issuer": self.there.issuer, "client_id": "opendmtq", **more.pop("settings", {})}
        return providers.add(db or self.db, {"kind": "oidc", "name": "Office", "settings": settings, "on": True,
                                             "secrets": {"client_secret": "s3cret: 100%"}, **more})

    def go(self, db=None, p=None, door="site", iss=True, **start):
        """A browser's whole way: the Arrived it comes back as."""
        db, p = db or self.db, p or self.p
        url, mark = handoff.start(db, p.id, door, BASE, **start)
        self.mark = mark
        sent = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.there.nonce = sent["nonce"]
        self.last = {"state": sent["state"], "code": "a-code", **({"iss": self.there.issuer} if iss else {})}
        return handoff.back(db, self.last, mark, "owner", "192.0.2.7", "keycloak")

    def test_a_whole_sign_in(self):
        # SSO-070: what goes to the provider and what comes of it, on every database; the second time the same account.
        for db in self.dbs:
            with self.subTest(db.dialect):
                p = self.provider(db)
                url, mark = handoff.start(db, p.id, "site", BASE, {"next": "/opendmtq/me.php"})
                at = urllib.parse.urlsplit(url)
                sent = dict(urllib.parse.parse_qsl(at.query))
                self.assertEqual(f"{at.scheme}://{at.netloc}{at.path}", self.there.issuer + "/auth")
                self.assertEqual({k: sent[k] for k in ("response_type", "client_id", "redirect_uri", "scope", "code_challenge_method")},
                                 {"response_type": "code", "client_id": "opendmtq", "redirect_uri": RETURN,
                                  "scope": "openid profile email", "code_challenge_method": "S256"})
                self.assertEqual(len(mark), 43)
                self.there.nonce = sent["nonce"]
                came = handoff.back(db, {"state": sent["state"], "code": "c0de", "iss": self.there.issuer}, mark, "owner", "192.0.2.7", "keycloak")
                self.assertEqual((came.outcome, came.why, came.door, came.who, came.account, came.made, came.admin, came.carry),
                                 ("ok", "", "site", "sena", "sena", True, False, {"next": "/opendmtq/me.php"}))
                form, authorization = self.there.forms[-1]
                # The secret goes as RFC 6749 says, and never in the form or an address.
                self.assertEqual(base64.b64decode(authorization.split(" ")[1]).decode(), "opendmtq:s3cret%3A+100%25")
                self.assertEqual({k: v for k, v in form.items() if k != "code_verifier"},
                                 {"grant_type": "authorization_code", "code": "c0de", "redirect_uri": RETURN})
                self.assertEqual(flows.challenge_of(form["code_verifier"]), sent["code_challenge"])
                kept = db.row("SELECT pass, note, admin FROM SiteUser WHERE name = 'sena'")
                self.assertTrue(mapping.is_external(kept[0]))
                # Its note is the owner's to write.
                self.assertEqual((kept[1], kept[2]), ("", 0))
                self.assertEqual(providers.one(db, p.id).settings["return_url"], RETURN)
                again = self.go(db, p)
                self.assertEqual((again.account, again.made), ("sena", False))
                self.assertEqual([(e["outcome"], e["who"], e["account"], e["address"]) for e in events.listed(db, p.id)],
                                 [("ok", "sena", "sena", "192.0.2.7")] * 2)

    def test_a_token_that_is_not_right(self):
        # SSO-071: each is refused by name, signs nobody in, makes no account, and is in the record.
        self.p = self.provider()
        there, now = self.there, int(time.time())
        public = KEYS["rsa"].public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        made = there.signed

        def unsigned():
            """A token with alg none and no signature."""
            return f"{b64(json.dumps({'alg': 'none', 'typ': 'JWT'}).encode())}.{b64(json.dumps(there.whole()).encode())}."

        def hmac_of_the_key():
            """A token signed with the provider's public key as if it were a shared secret."""
            import hashlib
            import hmac
            head = b64(json.dumps({"alg": "HS256", "kid": "first"}).encode()) + "." + b64(json.dumps(there.whole()).encode())
            return head + "." + b64(hmac.new(public, head.encode(), hashlib.sha256).digest())

        def changed():
            """A right token with another person written into it."""
            head, _, signature = made().split(".")
            return f"{head}.{b64(json.dumps(there.whole(sub='someone-else')).encode())}.{signature}"

        wrong = (
            ("alg none", unsigned, "token_signature"),
            ("HS256 with the public key", hmac_of_the_key, "token_signature"),
            ("HS256 with the client's secret", lambda: made(algorithm="HS256", key="s3cret: 100%" * 4), "token_signature"),
            ("another key under the same id", lambda: made(key=KEYS["other"]), "token_signature"),
            ("a key nobody published", lambda: made(kid="second"), "token_signature"),
            ("changed after it was signed", changed, "token_signature"),
            ("another issuer", lambda: made(iss="http://127.0.0.1/realms/other"), "token_issuer"),
            ("the issuer with a slash", lambda: made(iss=there.issuer + "/"), "token_issuer"),
            ("another audience", lambda: made(aud="another-server", azp="another-server"), "token_audience"),
            ("made for another of its clients", lambda: made(azp="another-server"), "token_audience"),
            ("several audiences and no word whose it is", lambda: made(aud=["opendmtq", "x"], azp=None), "token_audience"),
            ("too old", lambda: made(iat=now - 900, exp=now - 600), "token_time"),
            ("from the future", lambda: made(iat=now + 600, exp=now + 900), "token_time"),
            ("no end", lambda: made(exp=None), "token_bad"),
            ("another sign-in's nonce", lambda: made(nonce="another"), "token_nonce"),
            ("no nonce", lambda: made(nonce=None), "token_nonce"),
            ("no subject", lambda: made(sub=None), "token_bad"),
            ("a subject longer than one is", lambda: made(sub="x" * 256), "token_bad"),
            ("something to be understood that nobody here does", lambda: made(headers={"crit": ["x"], "x": 1}), "token_bad"),
            ("no token at all", lambda: "", "token_bad"),
            ("no token of any kind", lambda: "hello", "token_bad"),
        )
        for what, token, why in wrong:
            with self.subTest(what):
                there.token = token
                came = self.go()
                self.assertEqual((came.outcome, came.why, came.account), ("refused", why, ""))
                self.assertEqual(events.listed(self.db, self.p.id, 1)[0]["why"], why)
        self.assertEqual(self.db.value("SELECT COUNT(*) FROM SiteUser"), 0)
        # Within the 90 seconds that two clocks may be apart, either way.
        for off in (-80, 80):
            there.token = lambda: made(iat=now + off, exp=now + off + 60)
            self.assertEqual(self.go().outcome, "ok", off)

    def test_the_signatures_it_takes(self):
        # SSO-072: elliptic curves and EdDSA as well as RSA; a key its provider changed an hour ago is read again at once.
        self.p = self.provider()
        self.there.keys.update(curve=KEYS["ec"], edwards=KEYS["ed"])
        self.there.published = ["first", "curve", "edwards"]
        for kid, algorithm in (("first", "RS256"), ("first", "PS256"), ("curve", "ES256"), ("edwards", "EdDSA")):
            with self.subTest(algorithm):
                self.there.token = lambda: self.there.signed(kid=kid, algorithm=algorithm)
                # The key as a provider publishes it that says nothing of the algorithm.
                with mock.patch.object(Lying, "jwks", lambda s: {"keys": [{k: v for k, v in public_jwk(s.keys[i], i).items() if k != "alg"}
                                                                          for i in s.published]}):
                    oidc._kept.clear()
                    self.assertEqual(self.go().why, "")
        self.there.published, self.there.token = ["second"], lambda: self.there.signed(kid="second")
        # Not looked for again within the minute: a made-up key id cannot make this server ask for every sign-in.
        self.assertEqual(self.go().why, "token_signature")
        oidc._kept[self.p.id]["keys_at"] -= oidc.KEYS_AGAIN
        self.assertEqual(self.go().why, "")

    def test_a_state_and_a_code(self):
        # SSO-073: an answer with a wrong, used or another browser's state; another provider's; one that says no.
        self.p = self.provider()
        url, mark = handoff.start(self.db, self.p.id, "site", BASE)
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
        asked = len(self.there.asked)
        for what, query, whose in (("a wrong state", {"state": "x" * 43, "code": "c"}, mark), ("none", {"code": "c"}, mark),
                                   ("another browser's", {"state": state, "code": "c"}, flows.new_mark()),
                                   ("a browser with no mark", {"state": state, "code": "c"}, "")):
            with self.subTest(what):
                came = handoff.back(self.db, query, whose, "owner", key="keycloak")
                self.assertEqual((came.outcome, came.why, came.door), ("refused", "ran_out", ""))
        self.assertEqual(len(self.there.asked), asked, "the provider was asked")
        self.assertEqual(self.go().why, "")
        self.assertEqual(handoff.back(self.db, self.last, mark, "owner", key="keycloak").why, "ran_out")
        self.assertEqual(self.go(iss=False).why, "token_issuer")

        def answered(**query):
            """What comes of an answer of the provider's own."""
            to, m = handoff.start(self.db, self.p.id, "site", BASE)
            st = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(to).query))["state"]
            return handoff.back(self.db, {"state": st, "iss": self.there.issuer, **query}, m, "owner", key="keycloak").why

        self.assertEqual(answered(error="access_denied"), "cancelled")
        self.assertEqual(answered(error="server_error", error_description="<script>"), "provider_error")
        self.assertEqual(answered(iss="https://elsewhere.example.com", code="c"), "token_issuer")
        self.assertEqual(answered(), "bad_request")
        self.there.answers["/token"] = (400, {"error": "invalid_grant", "error_description": "Code not valid"})
        self.assertEqual(answered(code="used"), "code_refused")
        self.there.answers["/token"] = (401, {"error": "invalid_client"})
        self.assertEqual(answered(code="c"), "client_wrong")
        self.there.answers["/token"] = (400, {"error": "invalid_grant", "error_description": "Incorrect redirect_uri"})
        self.assertEqual(answered(code="c"), "return_refused")
        self.there.answers["/token"] = (502, b"<html>")
        self.assertEqual(answered(code="c"), "not_oidc")

    def test_what_the_token_leaves_out(self):
        # SSO-074: the groups in the userinfo alone; a userinfo of someone else, or that does not answer, lets nobody in.
        self.p = self.provider(rules={"rules": [{"group": "kept-out", "role": "refuse"}, {"group": "boss", "role": "admin"}], "default": "player"})
        self.there.claims = {"groups": None}
        self.assertEqual(self.go().admin, False)
        self.there.info = {"groups": ["/boss"]}
        self.assertEqual(self.go().admin, True)
        self.there.info = {"groups": ["/kept-out"]}
        before = self.db.value("SELECT pass FROM SiteUser WHERE name = 'sena'")
        self.assertEqual(self.go().why, "rules_refuse")
        # What they are signed in with elsewhere is made with the marker, which is another one now.
        self.assertNotEqual(self.db.value("SELECT pass FROM SiteUser WHERE name = 'sena'"), before)
        self.there.info = {"sub": "someone-else", "groups": []}
        self.assertEqual(self.go().why, "token_bad")
        self.there.info, path = {}, urllib.parse.urlsplit(self.there.issuer).path + "/userinfo"
        self.there.answers[path] = (403, {"error": "insufficient_scope"})
        self.assertEqual(self.go().why, "token_bad")
        # Entra ID's way to say that a person is in too many groups to name.
        self.there.answers.clear()
        self.there.claims = {"groups": None, "_claim_names": {"groups": "src1"}}
        self.assertEqual(self.go().why, "groups_cut")
        # Where no rule looks at a group, that keeps nobody out.
        providers.change(self.db, self.p.id, {"rules": {"rules": [], "default": "player"}})
        self.assertEqual(self.go().outcome, "ok")

    def test_a_document_that_is_none(self):
        # SSO-075: every way a discovery document can be wrong, named; nothing is sent to an address it has no business with.
        path = urllib.parse.urlsplit(self.there.issuer).path + "/.well-known/openid-configuration"
        kept = dict(self.there.document)
        for what, document, why in (
                ("another issuer", {"issuer": self.there.issuer + "/"}, "issuer_differs"),
                ("every organisation's", {"issuer": "https://login.example.com/{tenantid}/v2.0"}, "issuer_shared"),
                ("no codes", {"response_types_supported": ["id_token"]}, "no_code_flow"),
                ("keys without encryption on the internet", {"jwks_uri": "http://keys.example.com/certs"}, "not_oidc"),
                ("a token address that is none", {"token_endpoint": "file:///etc/passwd"}, "not_oidc"),
                ("a token address of another computer", {"token_endpoint": "http://169.254.169.254/token"}, "not_oidc"),
                ("keys of another computer", {"jwks_uri": "http://192.168.1.1/certs"}, "not_oidc"),
                ("a person's claims on another one", {"userinfo_endpoint": "http://192.168.1.1/me"}, "not_oidc"),
                ("a number for an address", {"userinfo_endpoint": 5}, "not_oidc"),
                ("no token address", {"token_endpoint": None}, "not_oidc")):
            with self.subTest(what):
                self.there.document = {**kept, **document}
                oidc._kept.clear()
                p = self.provider(name=what)
                self.assertEqual(self.why_of(handoff.start, self.db, p.id, "site", BASE), why)
                self.assertEqual(self.db.value("SELECT COUNT(*) FROM SignInFlow"), 0)
        self.there.document = kept
        p = self.provider()
        for what, answer, why in (("a page", (200, b"<html>hello</html>"), "not_oidc"), ("nothing there", (404, b""), "not_oidc"),
                                  ("more than 1 MB", (200, b" " * (oidc.MOST + 1)), "not_oidc"),
                                  ("sent to the internet without encryption", (302, b"", [("Location", "http://example.com/x")]), "not_oidc"),
                                  ("sent round and round", (302, b"", [("Location", path)]), "not_oidc")):
            with self.subTest(what):
                self.there.answers[path] = answer
                oidc._kept.clear()
                self.assertEqual(self.why_of(oidc.discover, p, self.db), why)
        # A document that moved is found where it is now.
        self.there.answers = {path: (302, b"", [("Location", "/moved")]), "/moved": (200, {
            "issuer": self.there.issuer, "authorization_endpoint": self.there.issuer + "/auth", "token_endpoint": self.there.issuer + "/token",
            "jwks_uri": self.there.issuer + "/certs"})}
        oidc._kept.clear()
        self.assertEqual(self.why_of(oidc.discover, p, self.db), "")
        # No secret goes after a redirect.
        self.there.answers["/token"] = (307, b"", [("Location", "/elsewhere")])
        self.there.forms.clear()
        self.assertEqual(self.why_of(oidc.exchange, p, self.db, oidc.discover(p, self.db), "c", RETURN, "v"), "not_oidc")
        self.assertEqual(len(self.there.forms), 1)

    def test_an_encrypted_service_stays_encrypted(self):
        # SSO-075: a service at https names no address without it, on the server's own network neither.
        issuer = "https://id.example.com/main"
        right = {"issuer": issuer, "authorization_endpoint": issuer + "/auth", "token_endpoint": issuer + "/token", "jwks_uri": issuer + "/certs",
                 "end_session_endpoint": "http://192.168.1.1/out"}
        p = trial.Tried("oidc", {"settings": {"issuer": issuer, "client_id": "c"}}, None)
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint", ""):
            oidc._kept.clear()
            said = {**right, **({name: "http://192.168.1.1/x"} if name else {})}
            with mock.patch.object(oidc, "ask", return_value=(200, {}, json.dumps(said).encode())):
                self.assertEqual(self.why_of(oidc.discover, p), "not_oidc" if name else "", name)
                if not name:
                    self.assertEqual(oidc.sign_out_url(None, p, "https://dmtq.example.com/"), "")

    def test_answers_that_are_odd(self):
        # SSO-074: whatever a service sends, the visitor reads what became of it and the record has a line for each: nothing goes
        # through as an error of this server's own, and no name is kept that a page or a database cannot have.
        far = json.dumps({"a": 1})[:-1].encode() + b', "b": ' + b"[" * 200000 + b"]" * 200000 + b"}"
        path = urllib.parse.urlsplit(self.there.issuer).path

        def raw(payload, header=None):
            """A token with that very payload, rightly signed."""
            parts = b64(json.dumps({"alg": "RS256", "kid": "first"}).encode() if header is None else header) + "." + b64(payload)
            return parts + "." + b64(KEYS["rsa"].sign(parts.encode(), padding.PKCS1v15(), hashes.SHA256()))

        text = lambda **claims: json.dumps({k: v for k, v in self.there.whole(**claims).items()})
        huge = "1" + "0" * 400
        for db in self.dbs:
            self.db = db
            for what, why, change in (
                    ("a time without end", "token_bad", {"token": lambda: raw(text(iat=7).replace('"iat": 7', '"iat": Infinity').encode())}),
                    ("no number", "token_bad", {"token": lambda: raw(text(exp=7).replace('"exp": 7', '"exp": NaN').encode())}),
                    ("a time of 400 digits", "token_bad", {"token": lambda: raw(text(iat=7).replace('"iat": 7', '"iat": ' + huge).encode())}),
                    ("a beginning of 400 digits", "", {"token": lambda: raw(text(nbf=7).replace('"nbf": 7', '"nbf": ' + huge).encode())}),
                    ("lists in lists in the token", "token_bad", {"token": lambda: raw(far)}),
                    ("lists in lists in its header", "token_bad", {"token": lambda: raw(b"{}", far)}),
                    ("half a letter in the id", "token_bad", {"claims": {"sub": "a\ud800"}}),
                    ("a zero in the id", "token_bad", {"claims": {"sub": "a\0b"}}),
                    ("a line end in the id", "token_bad", {"claims": {"sub": "a\nb"}}),
                    ("a number as the id", "token_bad", {"claims": {"sub": 7}}),
                    ("half a letter and a zero in the names", "", {"claims": {"name": "Se\ud800\0na", "preferred_username": "se\0na\udfff",
                                                                           "email": "\ud800@example.com", "groups": ["\ud800", None, 5, ["x"]]}}),
                    ("a number for where claims are", "", {"claims": {"_claim_names": 5}}),
                    ("nothing for the kinds of answers", "", {"document": {"response_types_supported": None, "grant_types_supported": 7,
                                                                         "token_endpoint_auth_methods_supported": 5}}),
                    ("lists in lists in the document", "not_oidc", {"answers": {path + "/.well-known/openid-configuration": (200, far)}}),
                    ("lists in lists in the keys", "no_keys", {"answers": {path + "/certs": (200, far)}}),
                    ("lists in lists in the tokens", "not_oidc", {"answers": {"/token": (200, far)}}),
                    ("a key that is none", "token_bad", {"answers": {path + "/certs": (200, {"keys": [
                        {**public_jwk(KEYS["rsa"], "first"), "e": 5}]})}})):
                with self.subTest(what, dialect=db.dialect):
                    self.there.claims, self.there.document, self.there.answers, self.there.token = {}, {}, {}, None
                    oidc._kept.clear()
                    self.p = self.provider(db, name=what, settings={"claim_groups": "groups"})
                    for name, value in change.items():
                        setattr(self.there, name, value)
                    try:
                        arrived = self.go(db, self.p)
                        self.assertEqual((arrived.why, arrived.outcome == "ok"), (why, not why))
                        # (One that could not begin has no line: the sign-in page said why.)
                        self.assertEqual(db.value("SELECT COUNT(*) FROM SignInEvent WHERE provider = ?", (self.p.id,)), 1)
                        json.dumps(arrived.public(), ensure_ascii=False).encode("utf-8")
                    except SignInError as e:
                        self.assertEqual(e.why, why)
                    providers.remove(db, self.p.id)
                    db.execute("DELETE FROM SiteUser")

    def test_read_once_an_hour(self):
        # SSO-076: a crowd's sign-ins read the document and the keys once; changed settings read them again.
        self.p = self.provider()
        for _ in range(5):
            self.assertEqual(self.go().why, "")
        self.assertEqual([p.rsplit("/", 1)[1] for p in self.there.asked if not p.endswith("token")], ["openid-configuration", "certs"])
        # A few seconds later the document again, to know that people can be sent there; its keys are the hour's.
        oidc._kept[self.p.id]["answered"] -= oidc.THERE
        for _ in range(5):
            self.assertEqual(self.go().why, "")
        self.assertEqual([p.rsplit("/", 1)[1] for p in self.there.asked if not p.endswith("token")], ["openid-configuration", "certs", "openid-configuration"])
        providers.change(self.db, self.p.id, {"settings": {"issuer": self.there.issuer + "x"}, "secrets": {"client_secret": "s3cret"}, "links": "keep"})
        self.assertEqual(self.why_of(handoff.start, self.db, self.p.id, "site", BASE), "issuer_differs")

    def test_the_test_of_a_provider(self):
        # SSO-077: each step's answer, kept or not, with a typed secret or the kept one; nothing is made, nobody signed in.
        fields = {"settings": {"preset": "keycloak", "issuer": self.there.issuer, "client_id": "opendmtq"}, "secrets": {"client_secret": "x"}}
        self.there.answers["/token"], self.there.registered = (400, {"error": "invalid_grant", "error_description": "Code not valid"}), [RETURN]
        answer = trial.run(self.db, "oidc", fields, return_url=RETURN)
        self.assertTrue(answer["ok"])
        self.assertEqual([(s["key"], s["state"], s["values"].get("fact")) for s in answer["steps"]],
                         [("reach", "ok", "ms"), ("tls", "ok", "plain"), ("document", "ok", "issuer"), ("keys", "ok", "keys"),
                          ("client", "ok", "client"), ("return", "ok", "return"), ("person", "ask", "try")])
        self.assertEqual((answer["found"]["algorithms"], answer["found"]["sign_out"]), (["RS256", "ES256"], True))
        self.assertEqual(oidc._kept, {})
        self.there.answers["/token"] = (401, {"error": "invalid_client", "error_description": "wrong secret x"})
        stopped = trial.run(self.db, "oidc", fields, return_url=RETURN)
        self.assertEqual([s["why"] for s in stopped["steps"] if s["state"] == "bad"], ["client_wrong"])
        self.assertNotIn("wrong secret", json.dumps(stopped))
        # The kept secret is used where none was typed.
        p = self.provider()
        self.there.answers["/token"], self.there.forms = (400, {"error": "invalid_grant"}), []
        self.assertTrue(trial.run(self.db, "oidc", {}, p, RETURN)["ok"])
        self.assertIn("s3cret", base64.b64decode(self.there.forms[-1][1].split(" ")[1]).decode())
        # An address its provider does not know: a page of the provider's own, with an error.
        self.there.answers[urllib.parse.urlsplit(self.there.issuer).path + "/auth"] = (400, b"Invalid parameter: redirect_uri")
        self.assertEqual([s["why"] for s in trial.run(self.db, "oidc", {}, p, RETURN)["steps"] if s["state"] == "bad"], ["return_refused"])
        # One that sends the browser on to a page of its own with the error: Authelia's own answers, and Google's.
        mismatch = base64.urlsafe_b64encode(b"\n\x15redirect_uri_mismatch\x12\x24You can't sign in to this app because").decode().rstrip("=")
        for to, step, why in (("consent/completion?error=invalid_request&error_description=The+%27redirect_uri%27+parameter+does+not+match", "return", "return_refused"),
                              ("consent/completion?error=invalid_client&error_description=Client+authentication+failed", "client", "client_wrong"),
                              (f"signin/oauth/error?authError={mismatch}&flowName=GeneralOAuthFlow", "return", "return_refused"),
                              ("signin/oauth/error?authError=Cg5pbnZhbGlkX2NsaWVudBIfVGhlIE9BdXRoIGNsaWVudCB3YXMgbm90IGZvdW5kLiCRAw", "client", "client_wrong"),
                              # Its sign-in page for any address, and messages that are none.
                              ("v3/signin/identifier?flowName=GeneralOAuthLite", "", ""), ("x?authError=A", "", ""), ("x?authError=Cg", "", ""), ("x?authError=%ED%95%9C", "", "")):
            self.there.answers[urllib.parse.urlsplit(self.there.issuer).path + "/auth"] = (302, b"", [("Location", f"{self.there.issuer}/{to}")])
            self.assertEqual([(s["key"], s["why"]) for s in trial.run(self.db, "oidc", {}, p, RETURN)["steps"] if s["state"] == "bad"],
                             [(step, why)] if why else [], to)
        with self.assertRaises(errors.BadFields):
            trial.run(self.db, "oidc", {"settings": {"issuer": "", "client_id": ""}})

    def test_an_address_called_a_wrong_client(self):
        # SSO-077: Authentik's token address answers an address it does not know as a wrong client; its sign-in page says which of the
        # two it is, and the owner reads that.
        given = {"settings": {"preset": "authentik", "issuer": self.there.issuer, "client_id": "opendmtq"}, "secrets": {"client_secret": "x"}}
        self.there.answers["/token"] = (400, {"error": "invalid_client", "error_description": "Client authentication failed (e.g., unknown client, no "
                                              "client authentication included, or unsupported authentication method)"})
        page = urllib.parse.urlsplit(self.there.issuer).path + "/auth"
        # Keycloak means the client by it, also where the address is wrong too: what comes first is said first.
        self.there.answers[page] = (400, b"Invalid parameter: redirect_uri")
        self.assertEqual([(s["key"], s["why"]) for s in trial.run(self.db, "oidc", given, return_url=RETURN)["steps"] if s["state"] == "bad"], [("client", "client_wrong")])
        self.there.document["token_endpoint"] = urllib.parse.urljoin(self.there.issuer, "/application/o/token/")
        for said, step, why in ((b"<h1>Redirect URI Error</h1> The request fails due to a missing, invalid, or mismatching redirection URI (redirect_uri).", "return", "return_refused"),
                                (b"<h1>Client ID Error</h1> The client identifier (client_id) is missing or invalid.", "client", "client_wrong"), (None, "client", "client_wrong")):
            self.there.answers.pop(page, None)
            if said:
                self.there.answers[page] = (400, said)
            answer = trial.run(self.db, "oidc", given, return_url=RETURN)
            self.assertEqual([(s["key"], s["why"]) for s in answer["steps"] if s["state"] == "bad"], [(step, why)])
            self.assertEqual([s["values"].get("fact") for s in answer["steps"] if s["key"] == "client"], ["client_unsure" if step == "return" else None])
        # One without a signing key signs with the client's secret and publishes none.
        self.there.document["id_token_signing_alg_values_supported"], self.there.published = ["HS256"], []
        stopped, = [s for s in trial.run(self.db, "oidc", given, return_url=RETURN)["steps"] if s["state"] == "bad"]
        words = trial.words(lambda key, **values: strings.text("en", key, **values), stopped)
        self.assertEqual((stopped["why"], words["fix"]), ("no_keys", "The client at the service needs a signing key (RS256)."))
        # An application's name typed wrong: the address that was asked is named whole.
        self.there.answers[urllib.parse.urlsplit(oidc.document_url(self.there.issuer)).path] = (404, b"Not Found")
        stopped, = [s for s in trial.run(self.db, "oidc", given, return_url=RETURN)["steps"] if s["state"] == "bad"]
        self.assertEqual((stopped["why"], stopped["values"]["address"]), ("not_oidc", self.there.issuer))

    def test_the_sign_out_there_comes_back(self):
        # SSO-077: a service that keeps the addresses to come back to after a sign-out apart (Zitadel's own answer) is found to lack this one
        # by the check, not by the people who end on it.
        given = {"settings": {"issuer": self.there.issuer, "client_id": "opendmtq", "sign_out_there": True}, "secrets": {"client_secret": "x"}}
        page = urllib.parse.urlsplit(self.there.issuer).path + "/logout"
        bad = lambda: [(s["key"], s["why"], s["values"].get("return_url")) for s in trial.run(self.db, "oidc", given, return_url=RETURN)["steps"] if s["state"] == "bad"]
        self.there.answers[page] = (400, {"error": "invalid_request", "error_description": "post_logout_redirect_uri invalid"})
        self.assertEqual(bad(), [("return", "sign_out_refused", RETURN)])
        # It is asked as a browser is sent there.
        self.assertEqual(self.there.queries[-1], {"client_id": "opendmtq", "post_logout_redirect_uri": RETURN})
        for what in ((302, b"", [("Location", RETURN)]), (200, b"Do you want to log out?")):
            self.there.answers[page] = what
            self.assertEqual(bad(), [])
        # One that this server does not reach is the browser's; one that nobody asked for is not asked.
        self.there.document["end_session_endpoint"] = "https://id.invalid/end"
        self.assertEqual(bad(), [])
        del self.there.document["end_session_endpoint"]
        self.there.answers[page], given["settings"]["sign_out_there"], n = (400, b""), False, len(self.there.asked)
        self.assertEqual((bad(), page in self.there.asked[n:]), ([], False))

    def test_where_people_come_back_to(self):
        # SSO-026: a service that was never signed in with and whose server has another address since; one that does not know the
        # address; one that shows its page for any. What its tile says after each, and after a test that found it registered.
        given = {"preset": "oidc", "issuer": self.there.issuer, "client_id": "opendmtq", "client_secret": "s3cret", "on": True}
        here, moved = BASE, "http://dmtq.example.test:8999"
        there = lambda base, p: handoff.return_url(base, p.key)
        self.there.answers["/token"] = (400, {"error": "invalid_grant"})
        for db in self.dbs:
            with self.subTest(db.dialect):
                state = lambda base: owner.state_of(owner.row(db, providers.one(db, p.id), base))
                fact = lambda base: next(s["values"].get("fact") or s["why"] for s in owner.test(db, {}, p.id, base)["steps"] if s["key"] == "return")
                p = owner.add(db, given, here)
                self.there.registered = [there(here, p)]
                self.assertEqual((state(here), state(moved)), ("on", "address"))
                # A test at the new address says why, and its tile says so too, until one at which it is registered.
                self.assertEqual((fact(moved), state(moved), state(here)), ("return_refused", "address", "on"))
                self.there.registered.append(there(moved, p))
                self.assertEqual((fact(moved), state(moved), state(here)), ("return", "on", "address"))
                self.assertEqual(owner.shown(owner.row(db, providers.one(db, p.id), moved))["registered_url"], there(moved, p))
                # One that was never registered at the address it was added at.
                providers.remove(db, p.id)
                p = owner.add(db, given, here)
                self.assertEqual((fact(moved), state(moved), state(here)), ("return", "on", "address"))
                self.there.registered = []
                self.assertEqual((fact(moved), state(moved)), ("return_refused", "address"))
                # One that takes any until somebody has signed in: its test knows nothing of the address, and changes nothing.
                self.there.registered = None
                self.assertEqual((fact(here), state(here)), ("return_unsure", "address"))
                # One that the steps kept on their way has none before it is turned on.
                providers.remove(db, p.id)
                p = owner.add(db, {**given, "on": False}, here)
                self.assertEqual(p.settings["return_url"], "")
                p = owner.turn(db, p.id, True, here)
                self.assertEqual((p.settings["return_url"], p.public(db)["changed_at"] > 0), (there(here, p), True))
                providers.remove(db, p.id)

    def test_a_trial_sign_in_and_a_link(self):
        # SSO-078: a trial through a provider that is off shows who it was and makes nothing; a link's address links an account.
        for db in self.dbs:
            with self.subTest(db.dialect):
                p = self.provider(db, on=False, rules={"rules": [{"group": "players", "role": "admin"}], "default": "player"})
                self.assertEqual(self.why_of(handoff.start, db, p.id, "site", BASE), "provider_off")
                made = handoff.open_once(db, BASE, "trial", p.id)
                self.assertTrue(made["url"].startswith(BASE + "/opendmtq/sso/open#"))
                self.assertIsNone(handoff.trial_result(db, made["result"]))
                key = made["url"].split("#")[1]
                opened = handoff.opened(db, key)
                self.assertIsNone(handoff.opened(db, key), "used twice")
                came = self.go(db, p, "test", carry=opened)
                self.assertEqual((came.outcome, came.account), ("ok", ""))
                result = handoff.trial_result(db, made["result"])
                self.assertEqual({k: result[k] for k in ("ok", "who", "groups", "role", "account", "new")},
                                 {"ok": True, "who": "sena", "groups": ["/players"], "role": "admin", "account": "sena", "new": True})
                self.assertNotIn("nonce", result["claims"])
                self.assertEqual(db.value("SELECT COUNT(*) FROM SiteUser"), 0)
                # One that does not go through is shown too, with why.
                made = handoff.open_once(db, BASE, "trial", p.id)
                self.there.token = lambda: self.there.signed(aud="x", azp="x")
                self.go(db, p, "test", carry=handoff.opened(db, made["url"].split("#")[1]))
                self.assertEqual(handoff.trial_result(db, made["result"])["why"], "token_audience")
                self.there.token = None
                db.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('mina', 'pbkdf2_sha256$x', '', 1)")
                self.assertEqual(self.why_of(handoff.open_once, db, BASE, "link", p.id, "nobody"), "no_account")
                link = handoff.open_once(db, BASE, "link", p.id, "MINA")
                came = self.go(db, p, "link", carry=handoff.opened(db, link["url"].split("#")[1], look=True))
                # Whom it would link, and nothing is linked before that is said to be right: once, however often it is pressed.
                self.assertEqual((came.outcome, came.who, came.account, links.account_of(db, p.id, "person-1")), ("ok", "sena", "mina", None))
                self.assertIsNone(handoff.going(db, came.going, flows.new_mark()), "another browser's")
                kept = handoff.going(db, came.going, self.mark)
                for _ in range(2):
                    came = handoff.link_them(db, kept, "owner")
                    self.assertEqual((came.outcome, came.account), ("ok", "mina"))
                self.assertEqual(links.account_of(db, p.id, "person-1"), "mina")
                # Neither is a sign-in: nobody has signed in with it yet.
                self.assertIsNone(providers.one(db, p.id).ok_at)
                providers.turn(db, p.id, True)
                self.assertEqual(self.go(db, p).account, "mina")
                self.assertTrue(providers.one(db, p.id).ok_at)
                self.assertEqual([(e["door"], e["outcome"], e["why"], e["who"], e["account"]) for e in events.listed(db, p.id)], [
                    ("site", "ok", "", "sena", "mina"), ("link", "ok", "", "sena", "mina"), ("test", "refused", "token_audience", "", ""),
                    ("test", "ok", "", "sena", "")])

    def test_what_a_trial_is_in_the_record(self):
        # SSO-078: what a sign-in of that person would have come to, and no sign-in; a service that answers it answers again.
        p = self.provider(rules={"rules": [{"group": "staff", "role": "player"}], "default": "refuse"})
        events.note(self.db, p.id, "site", "down", "no_answer", values={"address": "id.example.com:443"})
        self.db.execute("UPDATE IdentityProvider SET fail_at = fail_at - 60")
        self.assertEqual(owner.state_of(owner.row(self.db, providers.one(self.db, p.id), BASE)), "down")

        def trial_of(why):
            """One trial, and the record's line of it."""
            made = handoff.open_once(self.db, BASE, "trial", p.id)
            came = self.go(p=p, door="test", carry=handoff.opened(self.db, made["url"].split("#")[1]))
            self.assertEqual((came.outcome, handoff.trial_result(self.db, made["result"])["why"]), ("ok", why))
            line = events.listed(self.db, p.id)[0]
            return line["door"], line["outcome"], line["why"], line["who"], line["account"]

        self.assertEqual(trial_of("rules_refuse"), ("test", "not_allowed", "rules_refuse", "sena", ""))
        kept = providers.one(self.db, p.id)
        self.assertEqual((kept.ok_at, kept.fail_at, kept.fail_why), (None, None, None))
        self.assertEqual(owner.state_of(owner.row(self.db, kept, BASE)), "on")
        providers.change(self.db, p.id, {"rules": {"rules": [], "default": "player"}, "make_accounts": False})
        self.assertEqual(trial_of("no_account"), ("test", "not_allowed", "no_account", "sena", ""))
        # An account's link that another has already.
        for name in ("mina", "juno"):
            self.db.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES (?, 'pbkdf2_sha256$x', '', 1)", (name,))
        for name, came in (("mina", ("link", "ok", "")), ("juno", ("link", "not_allowed", "person_linked"))):
            link = handoff.open_once(self.db, BASE, "link", p.id, name)
            back = self.go(p=p, door="link", carry=handoff.opened(self.db, link["url"].split("#")[1], look=True))
            if back.ok:
                handoff.link_them(self.db, handoff.going(self.db, back.going, self.mark), "owner")
            line = events.listed(self.db, p.id)[0]
            self.assertEqual((line["door"], line["outcome"], line["why"]), came)
        self.assertIsNone(providers.one(self.db, p.id).ok_at)

    def test_one_that_is_away_is_said_here(self):
        # SSO-076: a service whose document is at hand and which answers no more: nobody is sent to it, its tile says so, and people
        # go there again the moment it is back. It is asked once in a few seconds, whoever comes.
        self.p = self.provider()
        self.assertEqual(self.go().why, "")
        path = urllib.parse.urlsplit(oidc.document_url(self.there.issuer)).path
        start = lambda: self.why_of(handoff.start, self.db, self.p.id, "site", BASE)
        later = lambda: oidc._kept[self.p.id].update(answered=None)
        asked = lambda: len([one for one in self.there.asked if one == path])
        for said, why in (((503, b"nothing behind the proxy"), "not_oidc"), ((200, {"issuer": "https://other.example"}), "issuer_differs")):
            later()
            self.there.answers[path] = said
            self.assertEqual((start(), start()), (why, why))
            line = events.listed(self.db, self.p.id)[0]
            self.assertEqual((line["door"], line["outcome"], line["why"]), ("site", "down", why))
        # It has had enough questions: it is there.
        self.there.answers[path] = (429, b"later")
        self.assertEqual(start(), "")
        self.there.answers.clear()
        later()
        before = asked()
        self.assertEqual([self.go().why for _ in range(4)], [""] * 4)
        self.assertEqual(asked(), before + 1)
        # Off altogether: told at once.
        later()
        self.there.shutdown()
        self.there.server_close()
        began = time.monotonic()
        self.assertEqual(start(), "no_answer")
        self.assertLess(time.monotonic() - began, 1)
        self.db.execute("UPDATE IdentityProvider SET ok_at = ok_at - 5")
        self.assertEqual(owner.state_of(owner.row(self.db, providers.one(self.db, self.p.id), BASE)), "down")

    def test_one_that_hangs_is_waited_for_a_moment(self):
        # SSO-016: its document at hand, and no answer: a visitor waits a few seconds and not ten, the next ones not at all.
        with silent() as port:
            p = providers.add(self.db, {"kind": "oidc", "name": "Hanging", "on": True, "settings": {"issuer": f"http://127.0.0.1:{port}/x", "client_id": "c"}})
            oidc._entry(p).update(document={"authorization_endpoint": f"http://127.0.0.1:{port}/auth"}, at=time.monotonic())
            with mock.patch.object(oidc, "LEAVING", 1.5):
                for least, most in ((1.4, 2.5), (0, 0.3)):
                    began = time.monotonic()
                    self.assertEqual(self.why_of(handoff.start, self.db, p.id, "site", BASE), "timeout")
                    self.assertTrue(least <= time.monotonic() - began < most, time.monotonic() - began)

    def test_a_sign_in_page_elsewhere(self):
        # SSO-076: a sign-in page on another server than the service's document: looked at too, as it is the one people see. Where this
        # server has no way to it the browser may have one: it is sent there.
        there = Lying()
        threading.Thread(target=there.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(there.server_close)
        self.there.document["authorization_endpoint"] = there.issuer + "/login"
        self.p = self.provider()
        later = lambda: oidc._kept[self.p.id].update(answered=None)
        start = lambda: self.why_of(handoff.start, self.db, self.p.id, "site", BASE)
        page = urllib.parse.urlsplit(there.issuer).path + "/login"
        there.answers[page] = (400, b"Missing parameters")
        self.assertEqual([self.go().why for _ in range(3)], [""] * 3)
        self.assertEqual(there.asked, [page])
        later()
        there.answers[page] = (503, b"")
        self.assertEqual(start(), "no_answer")
        there.answers.clear()
        self.assertEqual(start(), "")
        later()
        there.shutdown()
        there.server_close()
        self.assertEqual(start(), "no_answer")
        line = events.listed(self.db, self.p.id)[0]
        self.assertEqual((line["why"], line["values"]), ("no_answer", {"address": f"127.0.0.1:{there.server_address[1]}"}))
        # One this server never reached is the browser's alone.
        oidc.forget(self.p.id)
        for _ in range(2):
            self.assertEqual(start(), "")
            later()

    def test_no_document_sends_this_server_elsewhere(self):
        # SSO-075: a service without encryption on the server's own network whose document, or whose answer, names another computer
        # there: that one is not asked anything, by a sign-in or by the check. People's browsers go where it says, as ever.
        other = Lying()
        threading.Thread(target=other.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        # The same computer by another name, which is another one as far as the names go.
        elsewhere = other.issuer.replace("127.0.0.1", "localhost")
        self.there.document.update(authorization_endpoint=elsewhere + "/auth", end_session_endpoint=elsewhere + "/logout", scopes_supported=["openid", "groups"])
        self.p = self.provider(settings={"preset": "oidc", "sign_out_there": True}, key="keycloak")
        self.assertEqual(self.go().why, "")
        self.assertTrue(handoff.start(self.db, self.p.id, "site", BASE)[0].startswith(elsewhere + "/auth?"))
        self.there.answers["/token"] = (400, {"error": "invalid_grant"})
        answer = trial.run(self.db, "oidc", {}, self.p, RETURN)
        self.assertEqual((answer["ok"], [s["values"].get("fact") for s in answer["steps"] if s["key"] == "return"]), (True, ["return_unsure"]))
        # Authentik's word for a wrong client, which its sign-in page would tell from a wrong address.
        self.there.document["token_endpoint"] = urllib.parse.urljoin(self.there.issuer, "/application/o/token/")
        self.there.answers["/token"] = (400, {"error": "invalid_client"})
        self.assertEqual([s["why"] for s in trial.run(self.db, "oidc", {}, self.p, RETURN)["steps"] if s["state"] == "bad"], ["client_wrong"])
        # Sent on to it for the keys.
        self.there.answers[urllib.parse.urlsplit(self.there.issuer).path + "/certs"] = (302, b"", [("Location", elsewhere + "/certs")])
        self.assertEqual([s["why"] for s in trial.run(self.db, "oidc", {}, self.p, RETURN)["steps"] if s["state"] == "bad"], ["no_keys"])
        self.assertEqual(other.asked, [])

    def test_the_scope_that_names_groups(self):
        # SSO-070: a service that names groups to a client that asks for them so (Authelia, Dex) is asked for them without a setting,
        # and one whose client may not ask for them still signs people in.
        def scope():
            """What a sign-in's address asks for."""
            self.there.asked, self.there.queries = [], []
            url = handoff.start(self.db, self.p.id, "site", BASE)[0]
            return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["scope"]

        page = urllib.parse.urlsplit(self.there.issuer).path + "/auth"
        usual, whole = "openid profile email", "openid profile email groups"
        self.p = self.provider(settings={"preset": "oidc"})
        # One that has no such scope.
        self.assertEqual((scope(), page in self.there.asked), (usual, False))
        self.there.document["scopes_supported"] = ["openid", "groups"]
        oidc.forget(self.p.id)
        # Begun without a person once, for everybody who comes in the next minutes.
        self.assertEqual((scope(), self.there.asked.count(page)), (whole, 1))
        self.assertEqual((scope(), self.there.asked.count(page)), (whole, 0))
        # A client that lost the right to it, and got it back.
        self.there.scopes = usual.split()
        with mock.patch.object(oidc, "GROUPS_KEEP", -1):
            self.assertEqual(scope(), usual)
            self.there.scopes = None
            self.assertEqual(scope(), whole)
            # An answer that says nothing of the scope changes nothing.
            for answer in ((500, b""), (400, b"Invalid parameter: redirect_uri"), (303, b"", [("Location", RETURN + "?error=temporarily_unavailable")])):
                self.there.answers[page] = answer
                self.assertEqual(scope(), whole, answer)
                oidc.forget(self.p.id)
                self.assertEqual(scope(), usual, answer)
                del self.there.answers[page]
                self.assertEqual(scope(), whole)
        # Nobody is told that they are in no group because the question was not answered.
        real = oidc.ask

        def silent(provider, db, url, *a, **k):
            """The sign-in page does not answer."""
            if "/auth?" in url:
                raise SignInError("timeout", address="x", seconds=4)
            return real(provider, db, url, *a, **k)
        with mock.patch.object(oidc, "ask", silent), mock.patch.object(oidc, "GROUPS_KEEP", -1):
            self.assertEqual(scope(), whole)
            oidc.forget(self.p.id)
            self.assertEqual(self.why_of(handoff.start, self.db, self.p.id, "site", BASE), "timeout")
        # A crowd that comes before it is known waits at the service's gate, as for every other question.
        oidc.forget(self.p.id)
        reach._gates.clear()
        handoff.start(self.db, self.p.id, "site", BASE)
        oidc._kept[self.p.id]["groups"] = None
        self.there.asked = []
        with mock.patch.object(reach, "pass_through", side_effect=SignInError("timeout", address="x", seconds=4)):
            self.assertEqual(self.why_of(handoff.start, self.db, self.p.id, "site", BASE), "timeout")
        self.assertNotIn(page, self.there.asked)
        # Another client is asked about anew.
        self.assertEqual(scope(), whole)
        self.there.scopes = usual.split()
        providers.change(self.db, self.p.id, {"settings": {"client_id": "other"}})
        self.assertEqual(scope(), usual)
        self.there.scopes = None
        # What an owner typed is what is asked for, and so is a service's own preset.
        for settings in ({"scopes": "openid email"}, {"claim_groups": "roles"}, {"preset": "keycloak"}):
            oidc.forget(self.p.id)
            providers.change(self.db, self.p.id, {"settings": settings})
            self.assertNotIn("groups", scope(), settings)
            providers.change(self.db, self.p.id, {"settings": {"scopes": usual, "claim_groups": "groups", "preset": "oidc"}})

    def test_another_account(self):
        # SSO-078: someone whom the service knows by an account that may not come in: it is asked to ask them, with the word it has for
        # that; one whose document names no list of accounts, for the password.
        self.p = self.provider()
        prompt = lambda p, **how: dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(handoff.start(self.db, p.id, "site", BASE, **how)[0]).query)).get("prompt")
        self.assertEqual((prompt(self.p), prompt(self.p, other=True)), (None, "login"))
        for said, word in ((["none", "login", "consent"], "login"), (["none", "login", "select_account"], "select_account"), ("select_account", "login")):
            self.there.document["prompt_values_supported"] = said
            oidc.forget(self.p.id)
            self.assertEqual((prompt(self.p), prompt(self.p, other=True)), (None, word), said)
        self.there.document.clear()
        for preset in ("google", "entra"):
            oidc.forget(self.p.id)
            asked = types.SimpleNamespace(settings={**self.p.settings, "preset": preset}, id=self.p.id)
            self.assertEqual(oidc._asking(asked, {}), "select_account")
        asked.settings.update(preset="oidc", issuer="https://accounts.google.com")
        self.assertEqual(oidc._asking(asked, {}), "select_account")

    def test_at_each_door(self):
        # SSO-079: a provider that does not serve a door, is off, or is gone between the start and the return; the admin
        # pages take nobody without the rights, and make no account for one.
        self.p = self.provider(doors=["admin", "launcher"], rules={"rules": [{"group": "boss", "role": "admin"}], "default": "player"})
        self.assertEqual(self.why_of(handoff.start, self.db, self.p.id, "site", BASE), "door_closed")
        self.assertEqual(self.why_of(handoff.start, self.db, "none", "admin", BASE), "provider_gone")
        self.assertEqual((self.go(door="admin").why, self.db.value("SELECT COUNT(*) FROM SiteUser")), ("not_admin", 0))
        self.assertEqual(self.go(door="launcher").account, "sena")
        self.there.claims = {"groups": ["/boss"]}
        self.assertTrue(self.go(door="admin").admin)
        # The rights are gone at the provider: gone here at the next sign-in.
        self.there.claims = {}
        self.assertEqual(self.go(door="admin").why, "not_admin")
        self.assertEqual(self.db.value("SELECT admin FROM SiteUser WHERE name = 'sena'"), 0)
        self.db.execute("UPDATE SiteUser SET off = 1 WHERE name = 'sena'")
        self.assertEqual(self.go(door="launcher").why, "account_off")
        url, mark = handoff.start(self.db, self.p.id, "admin", BASE)
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
        providers.turn(self.db, self.p.id, False)
        self.assertEqual(handoff.back(self.db, {"state": state, "code": "c", "iss": self.there.issuer}, mark, "owner", key="keycloak").why, "provider_off")
        # One address begins as many as an event's people behind one router, and no more.
        providers.turn(self.db, self.p.id, True)
        with mock.patch.object(handoff, "STARTS", 3):
            for _ in range(3):
                handoff.start(self.db, self.p.id, "admin", BASE, address="192.0.2.7")
            self.assertEqual(self.why_of(handoff.start, self.db, self.p.id, "admin", BASE, address="192.0.2.7"), "too_many")
            handoff.start(self.db, self.p.id, "admin", BASE, address="192.0.2.8")

    def test_new_people_at_one_moment(self):
        # SSO-006: one person in eight tabs gets one account; eight people of one name get eight, and none an account that was
        # there or the owner's ID.
        for db in self.dbs:
            with self.subTest(db.dialect):
                p = self.provider(db)
                db.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('SENA', 'pbkdf2_sha256$x', '', 1, 1)")

                def many(subjects):
                    """Every subject signed in at the same moment, on a connection of its own: the accounts."""
                    out, gate = [None] * len(subjects), threading.Barrier(len(subjects))

                    def one(n):
                        """One of them."""
                        con = self.another(db)
                        gate.wait()
                        out[n] = mapping.settle(con, p, Person(subjects[n], "sena"), "sena-2").account

                    running = [threading.Thread(target=one, args=(n,)) for n in range(len(subjects))]
                    for r in running:
                        r.start()
                    for r in running:
                        r.join(60)
                    return out

                self.assertEqual(set(many(["tabs"] * 8)), {"sena-3"})
                came = many([f"person-{n}" for n in range(8)])
                self.assertEqual(sorted(came), [f"sena-{n}" for n in (10, 11, 4, 5, 6, 7, 8, 9)])
                self.assertEqual(db.value("SELECT pass FROM SiteUser WHERE name = 'sena'"), "pbkdf2_sha256$x")


@unittest.skipUnless(HAVE, "needs cryptography (the tools image has it)")
class Reaching(SignedIn):
    """SSO-013 to SSO-016: certificates that do not fit, and providers that take a connection and say nothing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tls = tempfile.mkdtemp(prefix="odq-signin-tls-")
        cls.addClassCleanup(shutil.rmtree, cls.tls, ignore_errors=True)
        cls.ca_key, cls.ca = cls.made("ca", None, None, ca=True)

    @classmethod
    def made(cls, name, names, use, days=(-1, 30), ca=False, by=None):
        """A certificate made into the class's folder: (its key, the certificate)."""
        import ipaddress
        from cryptography import x509
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
        key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        issuer_key, issuer = (key, subject) if ca or by == "itself" else (cls.ca_key, cls.ca.subject)
        build = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
                 .serial_number(x509.random_serial_number()).not_valid_before(now + datetime.timedelta(days=days[0]))
                 .not_valid_after(now + datetime.timedelta(days=days[1]))
                 .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
        if names:
            alt = [x509.IPAddress(ipaddress.ip_address(n)) if n[0].isdigit() else x509.DNSName(n) for n in names]
            build = build.add_extension(x509.SubjectAlternativeName(alt), critical=False)
            build = build.add_extension(x509.ExtendedKeyUsage([getattr(ExtendedKeyUsageOID, use)]), critical=False)
        cert = build.sign(issuer_key, hashes.SHA256())
        pem = serialization.Encoding.PEM
        with open(os.path.join(cls.tls, name + ".pem"), "wb") as f:
            f.write(cert.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        return key, cert

    def read(self, name):
        """A made certificate's file as text."""
        with open(os.path.join(self.tls, name + ".pem"), encoding="ascii") as f:
            return f.read()

    @contextlib.contextmanager
    def serving(self, certificate, clients=False, version=None, cuts=False):
        """A server with that certificate that ends every connection after the handshake (clients: it asks who connects; cuts:
        and drops whoever does not say it with a reset, not an end): its port."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(os.path.join(self.tls, certificate + ".pem"))
        if version:
            context.maximum_version = version
        if clients:
            context.verify_mode = ssl.CERT_REQUIRED
            context.load_verify_locations(os.path.join(self.tls, "ca.pem"))
        with socket.create_server(("127.0.0.1", 0)) as listening:
            listening.settimeout(0.2)
            ended = threading.Event()

            def serve():
                """One connection after another."""
                while not ended.is_set():
                    with contextlib.suppress(OSError):
                        one, _ = listening.accept()
                        one.settimeout(3)
                        if cuts:
                            # Closed at once and for good: what the other side sends after that is refused by the system.
                            one.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                        with contextlib.suppress(OSError), context.wrap_socket(one, server_side=True) as made:
                            made.recv(10)
                            made.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")

            running = threading.Thread(target=serve, daemon=True)
            running.start()
            try:
                yield listening.getsockname()[1]
            finally:
                ended.set()
                running.join(5)

    def asked(self, port, secure=True, **settings):
        """What a provider at port comes to: the SignInError of its discovery."""
        p = trial.Tried("oidc", {"settings": {"issuer": f"http{'s' if secure else ''}://127.0.0.1:{port}/x", "client_id": "c",
                                               "ca": self.read("ca"), **settings}}, None)
        try:
            oidc.discover(p, self.lite)
        except SignInError as e:
            return e
        self.fail("it answered")

    def test_a_certificate_that_does_not_fit(self):
        # SSO-013: each by its own name, with the names it has where the name is wrong.
        self.made("right", ["127.0.0.1"], "SERVER_AUTH")
        self.made("named", ["id.example.test", "other.example.test"], "SERVER_AUTH")
        self.made("ended", ["127.0.0.1"], "SERVER_AUTH", days=(-30, -1))
        self.made("stranger", ["127.0.0.1"], "SERVER_AUTH", by="itself")
        for certificate, why, values in (("right", "not_oidc", {}), ("named", "tls_name", {"names": "id.example.test, other.example.test"}),
                                         ("ended", "tls_expired", {}), ("stranger", "tls_authority", {})):
            with self.subTest(certificate), self.serving(certificate) as port:
                e = self.asked(port)
                self.assertEqual(e.why, why)
                self.assertEqual({k: e.values.get(k) for k in values}, values)
        # The system's authorities do not know the office's.
        with self.serving("right") as port:
            self.assertEqual(self.asked(port, ca="").why, "tls_authority")

    def test_a_provider_that_asks_who_connects(self):
        # SSO-014: no client certificate, one of another authority, the right one; with TLS 1.2, which says it in the
        # handshake, and 1.3, which says it after.
        self.made("right", ["127.0.0.1"], "SERVER_AUTH")
        self.made("us", ["dmtq.example.test"], "CLIENT_AUTH")
        self.made("not-us", ["dmtq.example.test"], "CLIENT_AUTH", by="itself")
        with self.serving("right", clients=True) as port:
            self.assertEqual(self.asked(port).why, "client_cert_needed")
            self.assertEqual(self.asked(port, client_cert=self.read("not-us")).why, "client_cert_refused")
            self.assertEqual(self.asked(port, client_cert=self.read("us")).why, "not_oidc")
        with self.serving("right", clients=True, version=ssl.TLSVersion.TLSv1_2) as port:
            self.assertEqual(self.asked(port, client_cert=self.read("not-us")).why, "client_cert_refused")
            self.assertEqual(self.asked(port, client_cert=self.read("us")).why, "not_oidc")
        # The connection dropped before the question is sent, as a fast server or a busy computer here has it: the server's word
        # is asked for again, and the reason is the same every time, of a web server and of a directory.
        secure = reach.secure

        def late(*args):
            """The encryption, and a moment in which the other side looks at who connected."""
            made = secure(*args)
            time.sleep(0.2)
            return made

        with self.serving("right", clients=True, cuts=True) as port, mock.patch.object(reach, "secure", late):
            for client, why in (({}, "client_cert_needed"), ({"client_cert": self.read("not-us")}, "client_cert_refused")):
                self.assertEqual(self.asked(port, **client).why, why)
                p = trial.Tried("ldap", {"settings": {"urls": [f"ldaps://127.0.0.1:{port}"], "base": "dc=example,dc=test",
                                                       "ca": self.read("ca"), **client}}, None)
                self.assertEqual(self.why_of(ldap.find, None, p, "sena"), why)

    def test_something_else_there(self):
        # SSO-015: nothing there, plain text where encryption is asked for, a name that is nobody's.
        with socket.create_server(("127.0.0.1", 0)) as s:
            closed = s.getsockname()[1]
        self.assertEqual(self.asked(closed).why, "no_answer")
        with silent(b"HTTP/1.1 400 Bad Request\r\n\r\n") as port:
            self.assertEqual(self.asked(port).why, "tls_none")
        p = trial.Tried("oidc", {"settings": {"issuer": "https://nobody.invalid/x", "client_id": "c"}}, None)
        self.assertEqual(self.why_of(oidc.discover, p, self.lite), "name_unknown")

    def test_a_crowd_at_one_that_hangs(self):
        # SSO-016: no more than a few wait for it, the others are told within about a second; after it was waited for in vain
        # one look at a time finds out whether it is back, and the owner's test puts it right at once.
        with silent() as port:
            p = providers.add(self.lite, {"kind": "oidc", "name": "Hanging", "on": True, "settings": {
                "issuer": f"http://127.0.0.1:{port}/x", "client_id": "c"}})
            took, gate = [], threading.Barrier(12)

            def one():
                """One visitor's start."""
                gate.wait()
                began = time.monotonic()
                with mock.patch.object(oidc, "ANSWER_SECONDS", 2):
                    why = self.why_of(oidc.discover_for_sign_in, p, self.lite)
                took.append((why, time.monotonic() - began))

            running = [threading.Thread(target=one) for _ in range(12)]
            for r in running:
                r.start()
            for r in running:
                r.join(30)
            self.assertEqual({why for why, _ in took}, {"timeout"})
            waited = [s for _, s in took if s > 1.8]
            self.assertEqual(len(waited), reach.AT_ONCE)
            self.assertLess(max(s for _, s in took if s <= 1.8), reach.SLOW + 0.6)
            began = time.monotonic()
            for _ in range(50):
                self.assertEqual(self.why_of(oidc.discover_for_sign_in, p, self.lite), "timeout")
            self.assertLess(time.monotonic() - began, 0.2)
            # Its rest is over: the next look is a real one.
            reach._gates[p.id].rest_until = 0
            with mock.patch.object(oidc, "ANSWER_SECONDS", 1):
                began = time.monotonic()
                self.why_of(oidc.discover_for_sign_in, p, self.lite)
                self.assertGreater(time.monotonic() - began, 0.9)
            providers.turn(self.lite, p.id, True)
            self.assertEqual(reach._gates, {})

    def test_threads_left_for_the_owner(self):
        # SSO-049: eight visitors, as many as the service has threads, at one that answered a moment ago and does not now: two
        # of them are told in a moment, so that the owner's own sign-in finds a thread. While it does answer, slowly, the same
        # eight are all served in their turn.
        p, ends = types.SimpleNamespace(id="one"), threading.Event()
        self.addCleanup(reach.forget, p.id)
        reach.forget(p.id)

        def visit(seconds, out):
            """One visitor's look, of so many seconds."""
            try:
                reach.pass_through(p, "dc", reach.within(5), lambda: ends.wait(seconds))
                out.append("")
            except reach.SignInError as e:
                out.append(e.why)

        def crowd(seconds):
            """Eight at once, and what each came to as they are done."""
            out = []
            for _ in range(8):
                threading.Thread(target=visit, args=(seconds, out), daemon=True).start()
            return out

        def came(out, number, within):
            """Whether so many are done within so many seconds."""
            until = time.monotonic() + within
            while len(out) < number and time.monotonic() < until:
                time.sleep(0.01)
            return len(out) >= number

        visit(0.02, [])
        out = crowd(5)
        self.assertTrue(came(out, 2, reach.SHORT + 0.25), out)
        self.assertEqual(out, ["timeout"] * 2)
        ends.set()
        self.assertTrue(came(out, 8, 2), out)
        ends.clear()
        reach.forget(p.id)
        visit(0.2, [])
        out = crowd(0.2)
        self.assertTrue(came(out, 8, 3), out)
        self.assertEqual(out, [""] * 8)


@unittest.skipUnless(HAVE and providers.library("ldap"), "needs ldap3 and cryptography (the tools image has them)")
class Directories(SignedIn):
    """SSO-017 to SSO-019, SSO-028, SSO-029: an ID and a password at a door, with directories made here: ldap.check() answers
    for each what a test says (what real ones answer is tests/signin/run.sh's)."""

    def setUp(self):
        super().setUp()
        self.people, self.asked = {}, []

        def check(db, provider, login, password, until=None, limit=None):
            """A directory by its name in people: {login: (password, Person)}, or the reason it gives everyone. (What is counted
            of wrong ones is test_signin_directories.py's.)"""
            self.asked.append((provider.name, login))
            there = self.people[provider.name]
            if isinstance(there, str):
                raise SignInError(there, address="dc", seconds=3)
            if login not in there:
                raise SignInError("nobody", login=login)
            right, person = there[login]
            if right != password:
                raise SignInError("password_wrong", login=person.login)
            return person

        patched = mock.patch.object(ldap, "check", check)
        patched.start()
        self.addCleanup(patched.stop)

    def directory(self, db, name, **more):
        """A directory kept, switched on."""
        return providers.add(db, {"kind": "ldap", "name": name, "on": True, "settings": {"urls": ["ldaps://dc.example.com"]}, **more})

    def test_what_counts_as_a_wrong_try(self):
        # SSO-048: whether the door keeps the try counted. While a directory is away, the password an account has here could be
        # guessed without end if it did not; a person whose password is there alone did nothing wrong.
        for db in self.dbs:
            with self.subTest(db.dialect):
                office = self.directory(db, "Office", rules={"rules": [{"group": "boss", "role": "player"}], "default": "refuse"})
                db.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('both', 'pbkdf2_sha256$x', '', 1), "
                           "('local', 'pbkdf2_sha256$x', '', 1), ('there', ?, '', 1)", (mapping.external_pass(),))
                for name in ("both", "there"):
                    links.link(db, office.id, name, name, name)
                counts = lambda login, password="pw": handoff.check_password(db, login, password, "site", "owner").public()["counts"]
                for away in ("timeout", "no_answer", "bind_wrong", "tls_expired"):
                    self.people = {"Office": away}
                    self.assertEqual([counts(n) for n in ("both", "local", "there", "nobody", "owner")], [True, True, False, False, True], away)
                self.people = {"Office": {n: ("pw", Person(n, n, groups=["boss"])) for n in ("both", "there")}}
                self.people["Office"]["no-group"] = ("pw", Person("n", "no-group"))
                # Answered: a wrong one counts, a right one that may not sign in does not.
                self.assertEqual([counts(n, "wrong") for n in ("both", "there", "nobody")], [True, True, True])
                self.assertEqual([counts(n) for n in ("both", "there", "no-group")], [False, False, False])
                # A directory says that a person is locked whatever was typed, and that one is off to the right password alone.
                for why, counted in (("person_locked", True), ("person_off", False), ("password_expired", False)):
                    with mock.patch.object(ldap, "check", side_effect=SignInError(why, login="there")):
                        self.assertEqual(counts("there"), counted, why)

    def test_who_is_asked(self):
        # SSO-017: an ID nobody has here, one without a password, one linked to a directory; never the owner's, a local
        # account's, or a text that can be no ID. The login there where it is another than the ID here.
        for db in self.dbs:
            with self.subTest(db.dialect):
                self.asked.clear()
                office, school = self.directory(db, "Office"), self.directory(db, "School")
                db.execute("INSERT INTO SiteUser (name, pass, note, created_at) VALUES ('local', 'pbkdf2_sha256$x', '', 1)")
                self.people = {"Office": {"sena": ("pw", Person("o1", "sena"))}, "School": {"sena": ("pw2", Person("s1", "sena"))}}
                check = lambda login, password: handoff.check_password(db, login, password, "site", "Owner", "192.0.2.7")
                for login, password in (("owner", "pw"), ("local", "pw"), ("sena", ""), ("", "pw"), ("two words", "pw"),
                                        ("x" * 192, "pw"), ("tab\there", "pw"), ("sena\n", "pw")):
                    came = check(login, password)
                    self.assertEqual((came.outcome, came.why), ("wrong", "nobody"), login)
                self.assertEqual(self.asked, [])
                self.assertEqual((check("sena", "pw").account, check("sena", "pw2").account), ("sena", "sena-2"))
                # The second one's person is found by the ID here too, as whoever they are there.
                self.asked.clear()
                self.assertEqual(check("sena-2", "pw2").account, "sena-2")
                self.assertEqual(self.asked, [("School", "sena")])
                # Their login there went to someone else: the account did not.
                self.people["School"]["sena"] = ("pw2", Person("s2", "sena"))
                self.assertEqual(check("sena-2", "pw2").why, "nobody")
                # A local account linked to the directory's person signs in with either password, and only that directory is
                # asked for it.
                links.unlink(db, office.id, "sena")
                links.link(db, office.id, "o1", "local", "sena")
                self.asked.clear()
                self.assertEqual(check("local", "pw").account, "local")
                self.assertEqual(self.asked, [("Office", "sena")])
                row = db.row("SELECT name, pass FROM SiteUser WHERE name = 'local'")
                self.assertTrue(handoff.asks_directories(db, "local", row))
                links.unlink(db, office.id, "local")
                self.assertFalse(handoff.asks_directories(db, "local", row))
                self.assertFalse(handoff.asks_directories(db, "a pasted password", None))
                self.assertTrue(handoff.asks_directories(db, "new", None))
                for p in (office, school):
                    providers.turn(db, p.id, False)
                self.assertFalse(handoff.asks_directories(db, "new", None))

    def test_the_most_telling_answer(self):
        # SSO-018: one that does not answer, one that knows nobody, one with a wrong password, in either order.
        office = self.directory(self.lite, "Office")
        self.directory(self.lite, "School")
        check = lambda: handoff.check_password(self.lite, "sena", "pw", "site", "owner")
        mine = {"sena": ("pw", Person("1", "sena"))}
        for there, outcome in (({"Office": "timeout", "School": {}}, ("down", "timeout", "Office")),
                               ({"Office": {}, "School": "no_answer"}, ("down", "no_answer", "School")),
                               ({"Office": {}, "School": {}}, ("wrong", "nobody", "")),
                               ({"Office": "timeout", "School": {"sena": ("other", Person("1", "sena"))}}, ("wrong", "password_wrong", "School")),
                               ({"Office": "person_off", "School": mine}, ("off", "person_off", "Office")),
                               ({"Office": "person_locked", "School": {}}, ("off", "person_locked", "Office")),
                               ({"Office": "person_locked", "School": mine}, ("ok", "", "School")),
                               ({"Office": "timeout", "School": mine}, ("ok", "", "School"))):
            with self.subTest(there):
                self.people = there
                came = check()
                self.assertEqual((came.outcome, came.why, came.name), outcome)
        # A directory whose secret came from another server is not asked, and its line is its tile's.
        self.people, self.asked = {"Office": mine, "School": mine}, []
        with mock.patch.object(providers.Provider, "problem", lambda p, db: "secret_unreadable" if p.id == office.id else ""):
            self.assertEqual(check().name, "School")
        self.assertEqual(self.asked, [("School", "sena")])

    def test_what_the_record_keeps(self):
        # SSO-019: the login of a person who is known there, a typed ID of a login's form, and never a typed text of another
        # form: a password typed into the ID's field is in no record.
        p = self.directory(self.lite, "Office", settings={"urls": ["ldaps://dc.example.com"], "preset": "ad"})
        self.people = {"Office": {"sena": ("pw", Person("1", "sena")), "Sena!": ("pw", Person("2", "sena.lee"))}}
        for typed, password, kept in (("sena", "wrong", "sena"), ("Sena!", "wrong", "sena.lee"), ("nobody", "pw", "nobody"),
                                      ("me@example.com", "pw", "me@example.com"), ("세나", "pw", "세나"), ("correct-horse!9", "pw", ""),
                                      ("p@ss@word", "pw", ""), ("$ecret", "pw", ""), ("a b", "pw", None), ("x" * 200, "pw", None)):
            with self.subTest(typed):
                self.lite.execute("DELETE FROM SignInEvent")
                self.assertNotEqual(handoff.check_password(self.lite, typed, password, "site", "owner").outcome, "ok")
                self.assertEqual([e["who"] for e in events.listed(self.lite, p.id)], [] if kept is None else [kept])

    def test_never_more_than_its_time(self):
        # SSO-028: two directories that take a connection and never answer: three seconds in all, then at once.
        mock.patch.stopall()
        with silent() as port:
            for name in ("Office", "School"):
                providers.add(self.lite, {"kind": "ldap", "name": name, "on": True, "settings": {"urls": [f"ldaps://127.0.0.1:{port}"]}})
            began = time.monotonic()
            came = handoff.check_password(self.lite, "sena", "pw", "site", "owner")
            took = time.monotonic() - began
            self.assertEqual((came.outcome, came.why), ("down", "timeout"))
            self.assertLess(took, handoff.CHECK_SECONDS + 0.5)
            self.assertGreater(took, 2)
            began = time.monotonic()
            self.assertEqual(handoff.check_password(self.lite, "sena", "pw", "site", "owner").why, "timeout")
            self.assertLess(time.monotonic() - began, 0.2)
            # One line for each in the record, not one for every visitor after it.
            self.assertEqual(self.lite.value("SELECT COUNT(*) FROM SignInEvent"), 2)

    def test_no_directory_there(self):
        # SSO-029: a web server's answer, garbage, a connection that ends; a second address that answers is used.
        mock.patch.stopall()
        for first, why in ((b"HTTP/1.1 400 Bad Request\r\n\r\n", "not_ldap"), (b"\x30\x84\x00\x00\x00\x02\x01\x01", "not_ldap")):
            with self.subTest(first), silent(first) as port:
                p = trial.Tried("ldap", {"settings": {"urls": [f"ldap://127.0.0.1:{port}"]}}, None)
                self.assertEqual(self.why_of(ldap.people, self.lite, p, until=reach.within(2)), why)
        with socket.create_server(("127.0.0.1", 0)) as s:
            closed = s.getsockname()[1]
        p = trial.Tried("ldap", {"settings": {"urls": [f"ldaps://127.0.0.1:{closed}", f"ldap://127.0.0.1:{closed}"]}}, None)
        self.assertEqual(self.why_of(ldap.people, self.lite, p), "no_answer")
        answer = trial.run(self.lite, "ldap", {"settings": {"urls": [f"ldaps://127.0.0.1:{closed}"]}})
        self.assertEqual([(s["key"], s["state"], s["why"]) for s in answer["steps"]][:2], [("reach", "bad", "no_answer"), ("tls", "skip", "")])


if __name__ == "__main__":
    unittest.main()
