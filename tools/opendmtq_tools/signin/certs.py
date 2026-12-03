"""The owner's certificate authority for a provider, and the client certificate and key a provider asks for: each the PEM
text itself, or the path of a PEM file on the server PC, as the owner gave it. An upload is kept as text in the provider's
row (a key's among its encrypted secrets), not as a file beside the server: every replica, a backup and a move then have it
with the provider. A path is read at each connection, so that a file renewed in its place is used from then on.

    text_of(value, why)                    the PEM text of either form, or SignInError why
    problem(value, what)                   "" or why it is not what it should be ("missing_file", "not_cert", "not_key")
    pair_problem(cert, key, password)      "" or why the certificate and its key do not go together
    context(settings, secrets)             an ssl.SSLContext that trusts and shows what the provider's settings say
"""

import contextlib
import os
import re
import ssl
import stat
import tempfile

from .errors import SignInError

# The largest PEM taken: a chain of certificates is a few KB, an authority's bundle a few hundred.
MAX = 512 * 1024

CERT = re.compile(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)
KEY = re.compile(r"-----BEGIN (?:RSA |EC |ENCRYPTED )?PRIVATE KEY-----.+?-----END (?:RSA |EC |ENCRYPTED )?PRIVATE KEY-----", re.S)


def is_text(value):
    """Whether a kept value is the PEM itself, not a path."""
    return "-----BEGIN " in str(value or "")


def _named(value):
    """A kept value as the words name it: its path, or what it is where the text itself was typed."""
    return "PEM" if is_text(value) else str(value)


def text_of(value, why="ca_unreadable"):
    """The PEM text a kept value stands for: itself, or the file at the path it is. Raises SignInError why (ca_unreadable,
    client_cert_unreadable) with the path for a file that cannot be read."""
    value = str(value or "")
    if is_text(value):
        return value
    try:
        # A file alone, and no more of it than a certificate can be: a device has no size and no end, a pipe waits for someone.
        if not stat.S_ISREG(os.stat(value).st_mode):
            raise OSError("not a file")
        with open(value, "rb") as f:
            read = f.read(MAX + 1)
        if len(read) > MAX:
            raise OSError("too large")
        return read.decode("ascii", "replace")
    except (OSError, ValueError) as e:
        raise SignInError(why, path=value) from e


def problem(value, what):
    """Why value is not a certificate (what "cert") or a private key (what "key"): "missing_file" for a path that cannot be
    read, "not_cert", "not_key", "too_long"; "" when it is one."""
    if len(str(value)) > MAX:
        return "too_long"
    try:
        text = text_of(value)
    except SignInError:
        return "missing_file"
    if what == "key":
        return "" if KEY.search(text) else "not_key"
    if not CERT.search(text):
        return "not_cert"
    try:
        # Read by the same library that will use it: a text between the two lines that is no certificate is refused here.
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata="\n".join(CERT.findall(text)))
    except (ssl.SSLError, ValueError):
        return "not_cert"
    return ""


@contextlib.contextmanager
def _files(*texts):
    """Each text as a file of its own for as long as the block runs: the ssl module takes a client certificate and its key
    by path alone. In a folder only this account reads, gone with the block."""
    with tempfile.TemporaryDirectory(prefix="odq-signin-") as folder:
        paths = []
        for i, text in enumerate(texts):
            path = os.path.join(folder, f"{i}.pem")
            # Made for its owner alone from its first moment.
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii",
                           errors="replace") as f:
                f.write(text)
            paths.append(path)
        yield paths


def _show(context, cert, key, password):
    """The client certificate and its key put into context, for a provider that asks for one."""
    with _files(text_of(cert, "client_cert_unreadable"), text_of(key or cert, "client_cert_unreadable")) as (c, k):
        # A password is always given: without one the ssl module asks for it on the server's terminal.
        context.load_cert_chain(c, k, password=lambda: password or "")


def pair_problem(cert, key, password=""):
    """Why the client certificate and its key do not go together: "key_wrong" (another certificate's key), "key_password"
    (the key is encrypted and the password does not open it), "missing_file"; "" when they do."""
    try:
        _show(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), cert, key, password)
    except SignInError:
        return "missing_file"
    except ssl.SSLError as e:
        return "key_wrong" if "KEY_VALUES_MISMATCH" in str(e) else "key_password" if "ENCRYPTED" in text_of(key or cert) else "key_wrong"
    except (OSError, ValueError):
        # OpenSSL says a wrong password with a plain OSError or ValueError on some versions.
        return "key_password"
    return ""


def context(settings, secrets=None):
    """How this server connects to a provider: its certificate always checked, by name, against the owner's authority where
    one is given (and only it, as the database's and the cache's are) or the system's; the client certificate shown where
    there is one. secrets: {"client_key", "client_key_password"} in clear. Raises SignInError ca_unreadable or
    client_cert_unreadable."""
    secrets = secrets or {}
    ca = settings.get("ca")
    try:
        found = CERT.findall(text_of(ca)) if ca else []
        if ca and not found:
            # An emptied file, or another one in its place: the ssl module would take the system's authorities for none.
            raise ValueError("no certificate in it")
        made = ssl.create_default_context(cadata="\n".join(found)) if ca else ssl.create_default_context()
    except (ssl.SSLError, ValueError) as e:
        raise SignInError("ca_unreadable", path=_named(ca)) from e
    # One answer for a certificate on every Python: from 3.13 the default refuses an office's own authority that was made
    # without the marks newer tools add (the authority key identifier), which every older one and the server's PHP take. The
    # chain, the name and the dates are checked as before.
    made.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    # Nothing older than TLS 1.2, whatever the system's own lowest is.
    made.minimum_version = max(made.minimum_version, ssl.TLSVersion.TLSv1_2)
    cert = settings.get("client_cert")
    if cert:
        try:
            _show(made, cert, secrets.get("client_key"), secrets.get("client_key_password"))
        except (ssl.SSLError, OSError, ValueError) as e:
            raise SignInError("client_cert_unreadable", path=_named(cert)) from e
    return made
