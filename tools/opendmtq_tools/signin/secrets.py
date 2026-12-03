"""The sign-in providers' secrets at rest (a client's secret, a directory account's password, a client certificate's key):
each encrypted with AES-256-GCM under the server's own key (ServerKey secrets, 32 random bytes made with the database), so
that the database's file, a backup of it or a dump shows none. The provider's id and the secret's name are the associated
data: a secret copied into another row or under another name does not open. Encrypted with the text are the places it may be sent
to, the ones it was typed for: with another address written into its row (a backup that was changed) it does not open either.

A backup carries the encrypted secrets and never the key. Restored on another server, a secret there does not open
(state() answers "unreadable") and is typed again; a move copies the key with everything else, so its secrets go on working.

    seal(db, provider, name, text, places)      the text as IdentityProvider.secrets keeps it: "v1:" and base64
    open_sealed(db, provider, name, sealed, places)     the text again, to be sent to those places, or secret_unreadable
    state(db, provider, name, sealed, places)   "none", "set", "unreadable"
    this_runs_key()                     the key this process read last (64 hexadecimal digits), or ""
"""

import base64
import binascii
import json
import secrets

from .. import shared
from .errors import SignInError

# The name of the key's row in ServerKey.
KEY = "secrets"

# How a kept secret begins: its version, so that another form can come beside this one later.
FORM = "v1:"

# AES-GCM's nonce, its recommended length (96 bits); a random one for each secret sealed.
NONCE_BYTES = 12

# The key this process read last, as ServerKey has it: for the restore of a damaged database, which can tell none of its own
# (admin/backups.py this_process_private).
_last_key = ""


def _library():
    """cryptography's AESGCM and its refusal. A host install updated without its packages has no such library: the sign-in
    providers then say so (no_library), and everything else of the server works."""
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise SignInError("no_library", library="cryptography") from e
    return AESGCM, InvalidTag


def key_bytes(db):
    """The server's key for the secrets, as 32 bytes: made with the database, or here where it is gone (a file restored
    over a damaged one): whoever asks first makes it, and every other process reads that one."""
    global _last_key
    kept = str(shared.secret(db, KEY, lambda: secrets.token_hex(32)) or "")
    try:
        key = bytes.fromhex(kept)
    except ValueError:
        key = b""
    if len(key) != 32:
        # A row written by hand or cut short: no secret opens with it and none is sealed with it.
        raise SignInError("secret_unreadable")
    _last_key = kept
    return key


def this_runs_key():
    """The key this process read last, as ServerKey keeps it, or "" where it read none."""
    return _last_key


def _bound_to(provider, name):
    """What a sealed secret belongs to: the provider's row and the secret's name there."""
    return f"{provider}/{name}".encode("utf-8")


def seal(db, provider, name, text, places=()):
    """text encrypted as the secret name of the provider (its id): what IdentityProvider.secrets keeps under name. places: the
    ones it may be sent to, as texts (providers.good_for(); none for a key, which is sent nowhere)."""
    aesgcm, _ = _library()
    # Never the same nonce twice under one key: random, and the few secrets a server keeps come nowhere near a repeat.
    nonce = secrets.token_bytes(NONCE_BYTES)
    held = json.dumps([text, sorted(places)], ensure_ascii=False).encode("utf-8")
    sealed = aesgcm(key_bytes(db)).encrypt(nonce, held, _bound_to(provider, name))
    return FORM + base64.b64encode(nonce + sealed).decode("ascii")


def open_sealed(db, provider, name, sealed, places=()):
    """The secret name of the provider in clear, for the connection that needs it: never for a page or an answer. places: where
    that connection may go. Raises SignInError secret_missing for none kept, secret_unreadable for one sealed with another
    server's key, for one that was typed for other places (or moved from another row, or cut short)."""
    if not sealed:
        raise SignInError("secret_missing", secret=name)
    aesgcm, refused = _library()
    if not str(sealed).startswith(FORM):
        raise SignInError("secret_unreadable", secret=name)
    try:
        raw = base64.b64decode(str(sealed)[len(FORM):], validate=True)
        text, typed_for = json.loads(aesgcm(key_bytes(db)).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _bound_to(provider, name)))
    except (refused, binascii.Error, ValueError, TypeError) as e:
        # No word of the key or the text in the error: which of the two does not fit cannot be told, and need not be.
        raise SignInError("secret_unreadable", secret=name) from e
    if set(places) - set(typed_for):
        # Its service has another address than the one it was typed for: whoever answers there is not told it.
        raise SignInError("secret_unreadable", secret=name)
    return text


def opens(key, provider, name, sealed, places=()):
    """Whether a kept secret opens with a key as ServerKey has it ("" for none there), to be sent to places: asked of no database, as
    a restored one may have no key yet. True where the library is not there: whether it opens cannot be told, and the provider says
    no_library."""
    try:
        aesgcm, refused = _library()
    except SignInError:
        return True
    try:
        raw = base64.b64decode(str(sealed).removeprefix(FORM), validate=True)
        _, typed_for = json.loads(aesgcm(bytes.fromhex(key)).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _bound_to(provider, name)))
    except (refused, binascii.Error, ValueError, TypeError):
        return False
    return str(sealed).startswith(FORM) and not set(places) - set(typed_for)


def state(db, provider, name, sealed, places=()):
    """What a page says of a kept secret: "none", "set", or "unreadable" (its key is not on this server, or it was typed for
    another address: it is typed again). "set" too where the library is not there: whether it opens cannot be told, and the provider
    says no_library."""
    if not sealed:
        return "none"
    try:
        open_sealed(db, provider, name, sealed, places)
    except SignInError as e:
        return "set" if e.why == "no_library" else "unreadable"
    return "set"
