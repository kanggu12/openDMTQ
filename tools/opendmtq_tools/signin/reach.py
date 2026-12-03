"""How this server reaches a sign-in provider, for both kinds: a connection that ends at one moment whatever the other side
does, its certificate checked, and every way it can fail as one of errors.py's names.

    within(seconds)                       the moment something must be done by (time.monotonic()'s clock)
    connect(host, port, until)            a connection to the first of the host's addresses that takes one
    secure(dial, context, host, at)       the connection dial() makes, encrypted, the certificate checked for host
    asks_who(dial, context, host, at)     whether one that was cut off after that was cut for want of a client certificate
    pass_through(provider, at, until, work)     work() done, unless the provider is known not to answer now

A provider that hangs must not take the server with it. The admin service answers on eight threads, and its owner signs in on
them too: no more than a few wait for one provider at a time, and one that let this server wait in vain is left alone for a
few seconds, its sign-ins answered at once with the reason it had."""

import contextlib
import socket
import ssl
import threading
import time

from . import certs
from .errors import SignInError

# How long a provider that did not answer in time is left alone, in seconds: long enough that the sign-ins of a whole crowd
# cost one look, short enough that a provider that is back is used again before anyone asks.
REST = 10
# The most that wait for one provider at once, and the most for all of them, of the admin service's eight threads.
AT_ONCE, AT_ONCE_ALL = 3, 6
# How long one look may take before the next visitor is told that the provider does not answer, when no more may wait.
SLOW = 1.0
# The same for a visitor whose wait would take one of the threads the rest of the server is left (AT_ONCE_ALL's others): a few
# times what the provider needed the last time it answered, and at least this long.
SHORT = 0.25


def within(seconds):
    """The moment seconds from now, as every until here is."""
    return time.monotonic() + seconds


def left(until):
    """The seconds left until that moment; raises TimeoutError when there are none."""
    rest = until - time.monotonic()
    if rest <= 0:
        raise TimeoutError("timed out")
    return rest


def at_of(host, port):
    """An address as the words show it: host:port, an IPv6 address in its brackets."""
    return f"[{host}]:{port}" if ":" in str(host) else f"{host}:{port}"


# ------------------------------------------------------------------------------------------------ one connection

class TooMuch(OSError):
    """More came than an answer may be long."""


class _Ends:
    """A socket whose every wait ends at one moment (until): a provider that sends a byte now and then holds nobody longer
    than one that sends none. room: the most bytes that are still taken (None: as many as come), so that one that never stops
    fills no memory."""

    until = None
    room = None
    # What ended it, for whoever is told only that it ended (a library that turns it into words of its own).
    failed = None
    # The first byte that came: whether the other side speaks what it should.
    first = b""

    def _timed(self, work, args):
        """work(*args), the time left its longest wait."""
        try:
            if self.until is not None:
                self.settimeout(left(self.until))
            return work(*args)
        except OSError as e:
            self.failed = e
            raise

    def recv(self, *args):
        """The next bytes, within the time left."""
        data = self._timed(super().recv, args)
        self.first = self.first or data[:1]
        if self.room is not None:
            self.room -= len(data)
            if self.room < 0:
                self.failed = TooMuch("an answer without end")
                raise self.failed
        return data

    def recv_into(self, *args):
        """The same, into a buffer (how the standard library's HTTP reads)."""
        return self._timed(super().recv_into, args)

    def sendall(self, *args):
        """Everything sent, within the time left."""
        return self._timed(super().sendall, args)


class _Plain(_Ends, socket.socket):
    """An unencrypted connection that ends."""


class _Secure(_Ends, ssl.SSLSocket):
    """An encrypted one."""


def _addresses(host, port, until):
    """The host's addresses, as getaddrinfo() gives them. The system's own look for a name cannot be given an end (a name
    server that does not answer is asked again and again, for half a minute): it runs beside, and what it finds after the end
    is nobody's."""
    found = []

    def look():
        """The system's look, its answer or its error left for the caller."""
        try:
            found.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except (OSError, UnicodeError) as e:
            found.append(e)

    looking = threading.Thread(target=look, daemon=True, name="signin-name")
    looking.start()
    looking.join(left(until))
    if not found:
        raise SignInError("name_unknown", host=host)
    if isinstance(found[0], Exception) or not found[0]:
        raise SignInError("name_unknown", host=host)
    return found[0]


def connect(host, port, until):
    """A connection to host at port, each of its addresses tried for its share of the time left (a name with an address the
    server PC has no way to is still reached by the other). Raises SignInError name_unknown, no_answer or timeout."""
    began, at = time.monotonic(), at_of(host, port)
    try:
        addresses = _addresses(host, port, until)
    except TimeoutError as e:
        raise SignInError("timeout", address=at, seconds=0) from e
    timed_out = False
    for n, (family, kind, protocol, _, address) in enumerate(addresses):
        try:
            made = _Plain(family, kind, protocol)
        except OSError:
            # A kind of address this system has none of.
            continue
        try:
            made.settimeout(left(until) / (len(addresses) - n))
            made.connect(address)
            # A sign-in is a few short questions: each goes out at once, not after the answer to the one before.
            made.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            made.until = until
            return made
        except OSError as e:
            timed_out = timed_out or isinstance(e, TimeoutError)
            made.close()
    if timed_out:
        raise SignInError("timeout", address=at, seconds=_whole(time.monotonic() - began))
    raise SignInError("no_answer", address=at)


def _whole(seconds):
    """Seconds as the words say them: whole ones, at least 1."""
    return max(1, round(seconds))


def secure(dial, context, host, at):
    """The connection dial() makes, encrypted: its certificate checked against context's authorities and for host's name.
    dial gives a new connection at the moment TLS begins (after a directory's StartTLS). Raises SignInError: what dial()
    raises, tls_*, client_cert_*, timeout."""
    context.sslsocket_class = _Secure
    plain, made = dial(), None
    until = plain.until
    began = time.monotonic()
    try:
        made = context.wrap_socket(plain, server_hostname=host, do_handshake_on_connect=False)
        made.until = until
        made.settimeout(left(until))
        made.do_handshake()
        return made
    except OSError as e:
        for one in (made, plain):
            if one is not None:
                with contextlib.suppress(OSError):
                    one.close()
        error = tls_error(e, at, host, _whole(time.monotonic() - began))
        if error.why == "tls_name":
            error.values["names"] = _names(dial, context, host)
        raise error from e


def asks_who(dial, context, host, at):
    """Why the other side cut a connection that was encrypted already and had no answer yet: client_cert_needed or
    client_cert_refused, or None for any other reason. With TLS 1.3 a server looks at who connects after the handshake is done
    here, and its word for it may be lost: what was sent meanwhile finds the connection closed, and the system tells of that
    instead. So once more, and nothing sent this time: its word is then the first thing that comes."""
    try:
        with contextlib.closing(secure(dial, context, host, at)) as made:
            made.until = min(made.until, within(WORD_SECONDS))
            made.recv(1)
    except SignInError as e:
        return e if e.why.startswith("client_cert") else None
    except OSError as e:
        error = tls_error(e, at, host)
        return error if error.why.startswith("client_cert") else None
    return None


# How long a server has for that word: it says it at once, or wants nothing and waits for a question.
WORD_SECONDS = 1.5


def tls_error(e, at, host="", seconds=0):
    """A failed connection's own error as one of errors.py's: for the handshake, and for a read after it (a server that wants
    a client certificate says so there). at: the address shown."""
    words = f"{getattr(e, 'reason', '') or ''} {e}".upper().replace(" ", "_")
    if isinstance(e, TimeoutError):
        return SignInError("timeout", address=at, seconds=seconds)
    if isinstance(e, ssl.SSLCertVerificationError):
        # OpenSSL's numbers: 9 and 10 the dates, 62 and 64 the name or the address; every other one the chain.
        code = getattr(e, "verify_code", 0)
        if code in (9, 10):
            return SignInError("tls_expired", address=at)
        if code in (62, 64):
            return SignInError("tls_name", host=host, names="")
        return SignInError("tls_authority", address=at)
    if "ALERT" in words:
        if "CERTIFICATE_REQUIRED" in words:
            return SignInError("client_cert_needed", address=at)
        if any(alert in words for alert in CLIENT_CERT_ALERTS):
            return SignInError("client_cert_refused", address=at)
    if isinstance(e, ssl.SSLEOFError) or not isinstance(e, ssl.SSLError) or any(sign in words for sign in NO_TLS):
        # Closed at the first bytes, or answered in plain text: nothing there speaks TLS.
        return SignInError("tls_none", address=at)
    return SignInError("tls_failed", address=at, detail=getattr(e, "reason", None) or str(e))


# The alerts a server sends when it refuses the certificate this server showed.
CLIENT_CERT_ALERTS = ("UNKNOWN_CA", "CERTIFICATE_EXPIRED", "BAD_CERTIFICATE", "CERTIFICATE_UNKNOWN", "CERTIFICATE_REVOKED",
                      "UNSUPPORTED_CERTIFICATE", "DECRYPT_ERROR", "ACCESS_DENIED")
# What OpenSSL says, by its release, when the other side's first bytes are no TLS.
NO_TLS = ("WRONG_VERSION_NUMBER", "RECORD_LAYER_FAILURE", "HTTP_REQUEST", "HTTPS_PROXY_REQUEST", "UNEXPECTED_EOF", "PACKET_LENGTH_TOO_LONG")


def _names(dial, context, host):
    """The names a certificate has that did not fit the address, for the words: read from a second connection with the name
    left out of the check and everything else of it as it was, which nothing is sent through. "" when it cannot be read."""
    try:
        context.check_hostname = False
        plain = dial()
        until = plain.until
        with contextlib.closing(context.wrap_socket(plain, server_hostname=host, do_handshake_on_connect=False)) as made:
            made.settimeout(left(until))
            made.do_handshake()
            return ", ".join(value for _, value in made.getpeercert().get("subjectAltName", ())) or subject_of(made)
    except (OSError, SignInError, ValueError):
        return ""
    finally:
        context.check_hostname = True


def subject_of(made):
    """The name the other side's certificate is made out to, as a page shows it."""
    parts = dict(pair for part in made.getpeercert().get("subject", ()) for pair in part)
    alt = [value for _, value in made.getpeercert().get("subjectAltName", ())]
    return parts.get("commonName") or (alt[0] if alt else "")


def context_of(provider, db):
    """How a provider is connected to: its settings' authorities and client certificate (certs.context), the key opened."""
    secrets = {name: provider.secret_or_empty(db, name) for name in ("client_key", "client_key_password")}
    return certs.context(provider.settings, secrets)


# ------------------------------------------------------------------------------------------------ a provider that hangs

class _Gate:
    """How many wait for one provider, and whether it is left alone for now."""

    def __init__(self):
        self.began = {}
        self.error = None
        self.rest_until = 0.0
        # How long its last look that came to an answer took; None until there was one.
        self.usual = None

    def patience(self, last_threads):
        """How long the oldest look under way may have taken for a visitor to wait for its end. last_threads: this visitor is
        one more than may be at the providers' altogether, and holds a thread the owner signs in on."""
        if not last_threads:
            return SLOW
        return SLOW / 2 if self.usual is None else min(SLOW, max(SHORT, 3 * self.usual))

    def refusal(self, everyone, last_threads):
        """The reason a new look is refused with now, "wait" for one that may wait for another to end, or None for one that
        may begin. everyone: every gate's looks under way; last_threads as patience() takes it."""
        now = time.monotonic()
        if self.error is not None and (now < self.rest_until or self.began):
            # It did not answer the last time: one look at a time finds out whether it is back.
            return self.error
        if len(self.began) < AT_ONCE and everyone < AT_ONCE_ALL:
            return None
        return "slow" if self.began and now - min(self.began.values()) > self.patience(last_threads) else "wait"


_gates = {}
# The visitors who wait for another's look to end, of all providers.
_waiting = []
_changed = threading.Condition()


def pass_through(provider, at, until, work):
    """work() done and its answer given, through the provider's own gate. Raises what work() raises; and at once, with
    .again set, the last reason of a provider that let this server wait in vain a moment ago, or timeout where as many wait
    for it already as may and none of them is done. at: its address, for the words; until: how long this one may wait."""
    me = object()
    began = time.monotonic()
    with _changed:
        here = _gates.setdefault(provider.id, _Gate())
        # In the order they came: the first few of those who wait may wait longest.
        _waiting.append(me)
        try:
            while True:
                everyone = sum(len(g.began) for g in _gates.values())
                refused = here.refusal(everyone, everyone + _waiting.index(me) >= AT_ONCE_ALL)
                if refused is None:
                    break
                if isinstance(refused, SignInError):
                    raise _again(refused)
                rest = until - time.monotonic()
                if refused == "slow" or rest <= 0:
                    raise _again(SignInError("timeout", address=at, seconds=_whole(time.monotonic() - began)))
                # Until another is done, or the ones under way have taken too long.
                _changed.wait(min(rest, SHORT / 5))
        finally:
            _waiting.remove(me)
        here.began[me] = time.monotonic()
    failed, answered = None, True
    try:
        return work()
    except SignInError as e:
        answered = e.outcome != "down"
        # Only a wait in vain costs the others something: a server that is off refuses at once, and is asked each time, so
        # that people sign in the moment it is back.
        failed = e if e.why in ("timeout", "name_unknown") and time.monotonic() - here.began[me] > SLOW / 2 else None
        raise
    finally:
        with _changed:
            took = time.monotonic() - here.began.pop(me)
            if answered:
                here.usual = took
            here.error, here.rest_until = failed, time.monotonic() + REST if failed else 0.0
            _changed.notify_all()


def _again(error):
    """error as one that nothing was asked for: the record keeps one line of a failure, not one for every visitor after it."""
    made = SignInError(error.why, **error.values)
    made.again = True
    return made


def forget(provider_id):
    """A provider's gate as new: its settings were changed, or the owner's test just reached it."""
    with _changed:
        _gates.pop(provider_id, None)
        _changed.notify_all()
