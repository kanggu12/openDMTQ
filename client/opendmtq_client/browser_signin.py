"""Signing in with one of the server's providers in the PC's own browser (RFC 8252; the protocol's names are sso.py's).

A Flow is one such sign-in: it listens on a free port of this PC's loopback address, gives the address for the browser to
open (address), and wait() gives the server's sign-in once the browser came back with its code, exactly as signing in
with a password gives it. The window and the command line run the same one.

The listener:
- is bound to 127.0.0.1 alone, so nothing on the network reaches it and Windows' firewall has nothing to ask about, on a
  port the system gives, which no other program can take over while it is held;
- takes one answer: a browser's tab on the page the server sends it to, at this address by its number, with a code or an
  error's name. Anything else (another path, another host's name for this address, a picture or a script of some web page
  that tries the ports of this PC, a second answer) is refused and changes nothing. Whose answer it is the exchange tells:
  a code fits the verifier of the launcher that began it and no other's (sso.py);
- answers the browser once the code is exchanged, so that the page says what came of it (done_page.py), and never before
  the launcher itself knows;
- is closed as soon as the sign-in ended in any way: done, refused, cancelled, out of time, the window closed. It lives in
  this process alone: a launcher that stops by itself leaves nothing listening.

No code and no verifier is logged, kept or shown, and no provider's token ever comes here: the server has those.
"""

import http.server
import logging
import socket
import socketserver
import sys
import threading
import time
import urllib.parse

from opendmtq_client import done_page, sso
from opendmtq_client import server as srv

log = logging.getLogger("opendmtq_client")

# How often the wait looks up (seconds): whether it was cancelled, whether its time ran out. Short, so that Ctrl+C in a
# terminal is heard at once (Windows tells Python of it only between two waits of the main thread).
TICK = 0.25
# How long a connection to the listener may take to say what it wants (seconds): a browser opens some it never uses.
READ_WAIT = 10
# How long the browser waits for what came of its code: the exchange's own limit (server.TIMEOUT) and a little.
ANSWER_WAIT = srv.TIMEOUT + 5
# How long the end of a flow waits for its page to reach the browser (seconds): the command line's process ends after it.
PAGE_WAIT = 3
# The connections answered at one time: a browser needs two or three, a program that opens hundreds gets no more.
MOST_AT_ONCE = 8


class Cancelled(Exception):
    """The player stopped the sign-in in the launcher (Cancel, another server, the window closed)."""


class OutOfTime(srv.ServerError):
    """Nothing came back from the browser in the time the server keeps a sign-in begun (sso.WAIT)."""


class _Listener(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """The loopback listener: each connection on a thread of its own (one a browser opened and never used must not keep
    the real answer waiting), the threads ending with the process."""

    daemon_threads = True
    block_on_close = False
    # On Windows, "reuse" would let another program listen on this very port beside this one and take the answer.
    allow_reuse_address = False

    def __init__(self, flow):
        self.flow = flow
        self.places = threading.BoundedSemaphore(MOST_AT_ONCE)
        # This PC's own address and nothing else's; port 0: a free one, which the system picks.
        super().__init__((sso.HOST, 0), _Back)

    def server_bind(self):
        if sys.platform == "win32":
            # And no other program may ask for it as a shared one either.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # As the plain TCP server binds: HTTPServer's own also looks up the address's name, which can take seconds on a
        # PC whose name server does not answer, and nothing here uses it.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        if not self.places.acquire(blocking=False):
            # As many as a browser could want are open already.
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.places.release()

    def handle_error(self, request, client_address):
        # A browser that went away while it was answered: nothing to say, and never the request itself in a log.
        log.info("a connection to the sign-in's page on this PC broke off (%s)", sys.exc_info()[0].__name__)


class _Back(http.server.BaseHTTPRequestHandler):
    """What the browser comes back to."""

    timeout = READ_WAIT
    # What it is, without Python's version.
    server_version, sys_version = "OpenDMTQ", ""

    def log_message(self, *args):
        # The request's line holds the code: no log ever has it.
        pass

    def do_GET(self):
        flow = self.server.flow
        path, _, query = self.path.partition("?")
        if self.headers.get("Host") != "%s:%d" % (sso.HOST, flow.port) or path != sso.DONE:
            # Another page (a browser asks for an icon by itself), or a name that leads to this address: a page of the web
            # whose name was pointed here would be one.
            return self._refuse(404)
        if self.headers.get("Sec-Fetch-Dest", "document") != "document":
            # Every browser of today says what it asks for: a page of the web that tries this PC's ports in the background
            # (as a picture, a script, a frame) is no tab the server sent here, and must not use up the one answer.
            return self._refuse(404)
        code, error = sso.returned(query)
        if not (code or error) or not flow.take(code, error):
            # No answer at all, or one after the one that was taken.
            return self._page(400, "warn", flow.words("signin.page.other"))
        # The launcher exchanges the code now; the page says what came of it.
        flow.told.wait(ANSWER_WAIT)
        tone, line = flow.outcome or ("warn", flow.words("signin.page.other"))
        try:
            self._page(200, tone, line)
        finally:
            flow.shown.set()

    def _headers(self, status, kind, length):
        self.send_response(status)
        for name, value in (("Content-Type", kind), ("Content-Length", str(length)), ("Connection", "close"),
                            # Kept by nothing, framed by nothing, and its address (the code is in it) told to nobody.
                            ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                            ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", done_page.POLICY)):
            self.send_header(name, value)
        self.end_headers()

    def _page(self, status, tone, line):
        body = self.server.flow.page(tone, line).encode("utf-8")
        self._headers(status, "text/html; charset=utf-8", len(body))
        self.wfile.write(body)

    def _refuse(self, status):
        self._headers(status, "text/plain; charset=utf-8", 0)


class Flow:
    """One sign-in in the browser at the server at `base`, with `provider` ({"id", "name"}, sso.providers). `words` (an
    i18n.Words) says the page the browser ends on, in the launcher's language; `server`, the server's name there.
    Listening from the moment it is made: OSError when this PC gives no port."""

    def __init__(self, base, provider, words, server=""):
        self.base, self.provider, self.words, self.server = base, provider, words, server
        # What only this launcher knows; the server is given its challenge alone.
        self._verifier = sso.secret()
        self._code = self._error = None
        self._lock = threading.Lock()
        # Something happened: the answer came, or Cancel.
        self._moved = threading.Event()
        self.cancelled = False
        # What came of it, (tone, a line), once the launcher knows; then the browser has its page.
        self.outcome = None
        self.told, self.shown = threading.Event(), threading.Event()
        self._listener = _Listener(self)
        self.port = self._listener.server_port
        self.address = sso.start_address(base, provider["id"], self.port, sso.challenge_of(self._verifier))
        self._thread = threading.Thread(target=self._listener.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True,
                                        name="sign-in-page")
        self._thread.start()

    @property
    def listening(self):
        """Whether the listener is there: from the start until the flow ended in any way."""
        return self._listener is not None

    def page(self, tone, line):
        """The page the browser ends on (done_page.py)."""
        return done_page.page(self.words, tone, line)

    def take(self, code, error):
        """The browser's answer, the first one alone: True when it was taken."""
        with self._lock:
            if self._moved.is_set():
                return False
            self._code, self._error = code, error
            self._moved.set()
            return True

    def cancel(self):
        """Stop it (from any thread): wait() ends with Cancelled, the listener closed."""
        with self._lock:
            self.cancelled = True
            self._moved.set()

    def wait(self, coming=None, seconds=None):
        """The server's sign-in ({"account", "expires", "cookie"}, as server.sign_in gives it) once the browser came back;
        Cancelled, OutOfTime, or the ServerError that says why there is none. `coming()` is told as the answer comes,
        before the server is asked for the sign-in. `seconds`: how long it waits (sso.WAIT). The listener is closed when
        this returns, however it does."""
        seconds = sso.WAIT if seconds is None else seconds
        ends = time.monotonic() + seconds
        try:
            while not self._moved.wait(min(TICK, max(0.0, ends - time.monotonic()))):
                if time.monotonic() >= ends and self.take(None, None):
                    # Taken by the clock: an answer that comes now is one too many.
                    raise OutOfTime("nothing came back from the browser in %d minutes" % (seconds // 60),
                                    "error.sso.timeout", name=self.provider["name"], m=max(1, int(seconds // 60)))
            if self.cancelled:
                raise Cancelled()
            if coming is not None:
                coming()
            if self._error:
                raise srv.refusal(self._error, self.provider["name"])
            answer = srv.sign_in_code(self.base, self._code, self._verifier, self.provider["name"])
            if self.cancelled:
                # Stopped while the server was asked: no sign-in is kept, and the page says so.
                raise Cancelled()
            self._tell("ok", self.words("signin.page.ok", account=answer["account"],
                                        server=self.server or urllib.parse.urlsplit(self.base).netloc))
            return answer
        except Cancelled:
            self._tell("warn", self.words("signin.page.cancelled"))
            raise
        except Exception as e:
            self._tell(sso.tone(e), self.words.error(e))
            raise
        finally:
            self.close()

    def _tell(self, tone, line):
        """What came of it, for the browser's page: the first word of it stands."""
        if self.outcome is None:
            self.outcome = (tone, line)
        self.told.set()

    def close(self):
        """Stop listening; the browser's page on its way gets a moment to reach it. Nothing to do a second time."""
        with self._lock:
            listener, self._listener = self._listener, None
            answering = (self._code or self._error) is not None
            # No answer is taken from here on.
            self._moved.set()
        if listener is None:
            return
        # The port first: the page goes out on its own connection.
        listener.shutdown()
        listener.server_close()
        self.told.set()
        if answering:
            self.shown.wait(PAGE_WAIT)
        # Nothing of it stays in memory longer than it must.
        self._verifier = self._code = None
