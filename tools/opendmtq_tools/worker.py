"""The worker: what the server does by itself, once for the whole server whatever the number of its parts'
copies: the webhooks' loop (admin/webhooks.py run_once, every few seconds), the daily backup's look (admin/backups.py,
every half an hour), the daily clean-up of the database (the migrations' runner's maintenance: plays and purchases older
than a year, what ran out of the sign-ins, links, throttles, leases and jobs), and the server's figures of the cache's
looks for the admin pages (every minute).

One worker works at a time: it holds the lease worker in the database (Lease, renewed every RENEW seconds while it runs);
another one waits, and takes the work over when the lease runs out (its holder stopped). On one PC the admin service
runs it in a thread of its own (WORKER=inside, the default: start_inside()); a worker of its own runs it as

    python3 -m opendmtq_tools.worker [--port 8001]

which answers /health, /ready (the lease's holder and its last round) and /metrics (this process's figures) on its own
port, for a cluster's probes and its Prometheus. WORKER=apart in the admin service's environment leaves the work to such
a worker.
"""

import argparse
import atexit
import http.server
import json
import logging
import os
import signal
import sys
import threading
import time

from . import shared

# The lease of the worker's work, its length and how often its holder renews it (seconds).
LEASE = "worker"
SECONDS = 30
RENEW = 10

# How often each piece of the work runs (seconds): the webhooks' look, the daily backup's look, the clean-up, the
# figures of the cache's looks.
WEBHOOKS_EVERY = 5
BACKUP_EVERY = 1800
CLEANUP_EVERY = 86400
FIGURES_EVERY = 60

# The port of a worker of its own (its probes and its figures).
PORT = 8001

# How often a process looks at LOG_FORMAT and LOG_LEVEL again (seconds): a change on the admin pages reaches every copy of
# the admin service and a worker of its own within it.
LOGGING_EVERY = 60

# The cache's looks of the last hour, from the server's figures and this process's own (metrics.Looks): the admin pages'
# Cache group reads them (LOOKS.last_hour()) where the worker runs inside the admin service.
LOOKS = None

# What the worker did last, for its readiness: {"holder": whether this process holds the lease, "round": when its last
# round ended, "why": what stopped the last one ("" for nothing)}.
state = {"holder": False, "round": 0, "why": "", "started": time.time()}
_state_lock = threading.Lock()

# Held while the loop takes or renews the lease, and while a stop is asked: a stop asked meanwhile waits for that take
# to end, and the loop takes nothing once it is asked (so the lease a stop gives back is not taken again after it).
_taking = threading.Lock()

# How long the admin service's end waits for the worker's round to end before it gives the lease back itself (a daily
# backup may be under way: its thread is left to the process's end).
STOP_WAIT = 5


def admin():
    """The admin pages' modules the work is theirs of (the webhooks' loop, the backups), imported at the first need: a
    worker of its own loads them as the admin service does, without serving their pages."""
    from .admin import backups, core, webhooks
    return core, webhooks, backups


def hold():
    """The worker's lease taken or renewed for this process: True while it holds it, False while another does or the
    database cannot be asked (nothing is done then: a database away has no work to give)."""
    try:
        with shared.database() as con:
            # With the address this server serves: a start on this database tells its own worker, which came up before it at
            # a new address, from another server's (odq_used_by_another in game/src/config.php).
            return shared.take_lease(con, LEASE, SECONDS, note=os.environ.get("PUBLIC_HOST", ""))
    except Exception:  # noqa: BLE001 - a database that cannot be asked: no work this round
        return False


def give_up():
    """The lease given back (a worker that stops): the next takes the work over without waiting for its time."""
    try:
        with shared.database() as con:
            shared.give_back(con, LEASE)
    except Exception:  # noqa: BLE001 - its time runs out by itself
        pass


def cleanup_python(con):
    """The clean-up of what the admin pages keep that ran out, for a server whose runner cannot run (no PHP's command line
    here): the same statements as the runner's maintenance for these tables."""
    now = int(time.time())
    con.execute("DELETE FROM AdminSession WHERE until < ?", (now,))
    con.execute("DELETE FROM OneTimeLink WHERE expires < ?", (now,))
    con.execute("DELETE FROM ShownOnce WHERE expires < ?", (now,))
    con.execute("DELETE FROM SignInTry WHERE at < ?", (now - 1800,))
    con.execute("DELETE FROM Lease WHERE until < ?", (now,))
    # The sign-ins that left for a provider and did not come back, and the record of the ones that did: a month of it, each
    # provider's newest 1,000 (maintenance.php's PROVIDER_DAYS and PROVIDER_ROWS).
    con.execute("DELETE FROM SignInFlow WHERE expires < ?", (now,))
    con.execute("DELETE FROM SignInEvent WHERE at < ?", (now - 30 * 86400,))
    con.execute("DELETE FROM SignInEvent WHERE id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY provider "
                "ORDER BY id DESC) AS n FROM SignInEvent) AS ranked WHERE n > 1000)")
    # The jobs: every running one and the newest twenty ended, as the runner keeps them (through a derived table: MySQL
    # reads its own table in a subquery no other way).
    con.execute("DELETE FROM Job WHERE ended IS NOT NULL AND id NOT IN (SELECT id FROM (SELECT id FROM Job "
                "WHERE ended IS NOT NULL ORDER BY ended DESC, id DESC LIMIT 20) AS keep)")


def cleanup():
    """The daily clean-up: the migrations' runner's maintenance (setup-db.php --maintenance, the server's own clean-ups),
    or this process's own of the admin pages' tables where the runner cannot run. Returns what it said."""
    core, _, _ = admin()
    code, said = core.setup_db("--maintenance", timeout=600)
    if code == 0:
        return said
    if code is not None:
        core.app.logger.warning("worker: setup-db.php --maintenance: %s", said)
    with shared.database() as con:
        cleanup_python(con)
    return said


def figures():
    """The cache's looks since the last minute: from the server's own figures (its /opendmtq/metrics, signed with the
    internal key) and this process's, into LOOKS."""
    global LOOKS
    from . import metrics
    core, _, _ = admin()
    if LOOKS is None:
        LOOKS = metrics.Looks()
    with shared.database() as con:
        key = metrics.internal_key(lambda: con)
    text = metrics.fetch(f"{core.SERVER_URL}/opendmtq/metrics", key) or ""
    hits, misses = metrics.cache_looks(text)
    own_hits, own_misses = metrics.cache_looks(metrics.render())
    LOOKS.note(hits + own_hits, misses + own_misses)


def run(stop, sleep=time.sleep):
    """The worker's loop until stop is set: each round, the lease first; then whatever is due of the work. Every piece's
    failure is said in the log once for the same reason and tried again at its next turn."""
    core, webhooks, backups = admin()
    from . import metrics
    # The daily backup's first look half an hour after the start, as the admin service's own thread looked before 0.12.0;
    # the clean-up five minutes after it (a server that restarts often still gets it).
    due = {"webhooks": 0.0, "backup": time.time() + BACKUP_EVERY, "cleanup": time.time() + 300, "figures": 0.0}
    said = {}
    backups.clear_partial_backups()
    while not stop.is_set():
        with _taking:
            # A stop asked while this round waited takes nothing more: the lease it gives back stays given back.
            held = False if stop.is_set() else hold()
        metrics.lease_held(LEASE, held)
        with _state_lock:
            state["holder"] = held
        if held:
            now = time.time()
            for piece, every, work in (("webhooks", WEBHOOKS_EVERY, webhooks.run_once),
                                       ("backup", BACKUP_EVERY, backups.daily_look),
                                       ("cleanup", CLEANUP_EVERY, cleanup),
                                       ("figures", FIGURES_EVERY, figures)):
                if now < due[piece]:
                    continue
                due[piece] = now + every
                try:
                    work()
                    said.pop(piece, None)
                except Exception as e:  # noqa: BLE001 - the next turn tries again
                    why = f"{e.__class__.__name__}: {e}"
                    if said.get(piece) != why:
                        core.app.logger.warning("worker: %s: %s", piece, why)
                    said[piece] = why
            with _state_lock:
                state["round"] = time.time()
                state["why"] = "; ".join(f"{k}: {v}" for k, v in said.items())
        # The next round: the webhooks' look is the shortest wait of all.
        stop.wait(min(WEBHOOKS_EVERY, RENEW))
    if state["holder"]:
        give_up()
        metrics.lease_held(LEASE, False)


class PartLines(logging.Formatter):
    """The admin service's JSON lines (admin/settings.py JsonLines) with this process's own part in them (metrics.PART:
    worker for a worker of its own), the rest as they are."""

    def __init__(self, inner, part):
        super().__init__()
        self.inner, self.part = inner, part

    def format(self, record):
        line = json.loads(self.inner.format(record))
        line["part"] = self.part
        return json.dumps(line, ensure_ascii=False)


def follow_logging():
    """This process's own log lines in the form and at the level LOG_FORMAT and LOG_LEVEL say now (the environment, else
    what the admin pages keep in the database): at the admin service's start, a worker's, and every LOGGING_EVERY
    seconds after, so that they hold from the start and a change on any copy's pages holds in every one. True (the start's
    work is done) whatever it found: a database that does not answer gives the defaults until the next look."""
    from . import metrics
    from .admin import core, settings
    form, _ = settings.apply_logging()
    if form == "json" and metrics.PART != "admin":
        # The lines of a part that is not the admin service say which it is.
        for logger in (logging.getLogger(), core.app.logger, logging.getLogger("opendmtq")):
            for handler in logger.handlers:
                inner = handler.formatter.inner if isinstance(handler.formatter, PartLines) else handler.formatter
                if isinstance(inner, settings.JsonLines):
                    handler.setFormatter(PartLines(inner, metrics.PART))
    return True


_logging = []


def start_following_logging(every=None):
    """follow_logging() in a thread of its own every LOGGING_EVERY seconds, once a process (its first look is the start's:
    the admin service's start work, a worker's main()); not with OPENDMTQ_WEBHOOK_LOOP=off, where the tests turn the
    process's work themselves (start_inside)."""
    if _logging:
        return _logging[0]
    if os.environ.get("OPENDMTQ_WEBHOOK_LOOP", "on") == "off" and every is None:
        return None

    def loop():
        while True:
            time.sleep(every or LOGGING_EVERY)
            try:
                follow_logging()
            except Exception:  # noqa: BLE001 - the next look tries again; the lines stay as they were meanwhile
                pass

    thread = threading.Thread(target=loop, name="logging", daemon=True)
    thread.start()
    _logging.append(thread)
    return thread


_inside = []


def start_inside():
    """The worker in a thread of the admin service (one PC, WORKER=inside): once a process; not with WORKER=apart (a
    worker of its own does the work), nor with OPENDMTQ_WEBHOOK_LOOP=off (the tests turn the work themselves). Stopped
    at the process's end, its lease given back (stop_inside): another server that starts on the database next need not
    wait for the lease to run out."""
    if os.environ.get("WORKER", "inside") == "apart" or os.environ.get("OPENDMTQ_WEBHOOK_LOOP", "on") == "off":
        return None
    if _inside:
        return _inside[0]
    stop = threading.Event()
    thread = threading.Thread(target=run, args=(stop,), name="worker", daemon=True)
    _inside.append((thread, stop))
    thread.start()
    # The process's end, however it is asked for: gunicorn's own stop ends it by sys.exit (the exit's hooks run), Ctrl+C
    # and waitress's end too; a SIGTERM where nothing else listens for it (waitress on Linux and macOS, as the host
    # program stops it) ends the process at once, before any hook, so it is listened for here.
    atexit.register(stop_inside)
    stop_on_term()
    return _inside[0]


def stop_inside(wait=None):
    """The worker's thread in this process stopped and its lease given back (the admin service's end): the next round
    takes nothing, the round under way has a moment to end (it gives the lease back itself), and the lease is given
    back here whatever that round still does (a daily backup that takes minutes). Nothing where the worker does not run
    here."""
    if not _inside:
        return
    thread, stop = _inside[0]
    with _taking:
        # A take under way ends first; none comes after.
        stop.set()
    thread.join(STOP_WAIT if wait is None else wait)
    # Only this process's own lease goes (give_back's condition): another holder's stays.
    give_up()
    with _state_lock:
        state["holder"] = False


def stop_on_term():
    """A SIGTERM the process would end at once on (nothing listens for it: its default) stops the worker first, its lease
    given back, then ends the process as it would have. Only from the main thread (where Python takes signals), and
    never over a handler of the server's own (gunicorn's, which ends the process by an exit whose hooks run)."""
    if threading.current_thread() is not threading.main_thread():
        return
    try:
        if signal.getsignal(signal.SIGTERM) is not signal.SIG_DFL:
            return
    except (AttributeError, ValueError):
        return

    def ended(signum, frame):
        stop_inside()
        # As it would have ended: the signal's own default, sent again.
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    try:
        signal.signal(signal.SIGTERM, ended)
    except (ValueError, OSError):
        # Not in the main thread after all, or a system without it: the exit's hook stays.
        pass


def ready():
    """(ready, answer) of a worker of its own, for its probe: the database answers and is at the schema's version; the
    lease's holder (this process or another) and its last round."""
    from .data import db as data_db
    core, _, _ = admin()
    # The part it is, as the server's parts name theirs in their probes' answers (portal/ready.php's role).
    answer = {"ready": False, "role": "worker", "holder": False, "round": None}
    with _state_lock:
        answer.update(holder=state["holder"], round=int(state["round"]) or None, why=state["why"] or None)
    try:
        with shared.database() as con:
            version = con.schema_version()
            held = shared.lease_holder(con, LEASE)
    except data_db.DbError:
        answer["why"] = "database"
        return False, answer
    schema = core.schema()
    if schema is not None and version != schema.version:
        answer["why"] = "schema_behind" if (version or 0) < schema.version else "schema_ahead"
        return False, answer
    answer["ready"] = True
    answer["lease"] = {"held_here": bool(held and held[0] == shared.HOLDER), "until": held[1] if held else None}
    return True, answer


class Probes(http.server.BaseHTTPRequestHandler):
    """A worker of its own's port: /health (it answers), /ready (ready()), /metrics (metrics.answer)."""

    def log_message(self, *args):
        # The probes come every few seconds: nothing of them in the log.
        return

    def send(self, status, body, kind="application/json", headers=()):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers:
            if name.lower() not in ("content-type", "content-length"):
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        from . import metrics, server_data
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self.send(200, json.dumps({"ok": True, "role": "worker"}))
        if path == "/ready":
            ok, answer = ready()
            return self.send(200 if ok else 503, json.dumps(answer))
        if path == "/metrics":
            from .data.cache import Cache
            with shared.database() as con:
                status, headers, body = metrics.answer(
                    self.client_address[0], self.headers, database=lambda: con, cache=Cache.main(database=lambda: con),
                    sizes={p: v["bytes"] for p, v in server_data.sizes(server_data.Layout()).items()})
            kind = next((v for k, v in headers if k.lower() == "content-type"), "text/plain")
            return self.send(status, body, kind, headers)
        return self.send(404, json.dumps({"error": "not_found"}))


def main(argv=None):
    """A worker of its own: its probes' port, then the work until it is stopped (SIGTERM ends it, the lease given back)."""
    import signal
    from . import metrics
    parser = argparse.ArgumentParser(prog="python3 -m opendmtq_tools.worker", description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKER_PORT", PORT)))
    args = parser.parse_args(argv)
    metrics.set_part("worker")
    metrics.watch_database()
    # Its lines as LOG_FORMAT and LOG_LEVEL say from its start, and again every minute (a change on the admin pages).
    try:
        follow_logging()
    except Exception:  # noqa: BLE001 - the admin pages' modules or the database not there yet: the next look takes them
        pass
    start_following_logging()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), Probes)
    threading.Thread(target=server.serve_forever, name="probes", daemon=True).start()
    stop = threading.Event()
    # A stop asked of the process (docker stop, a pod's end) ends the loop and gives the lease back.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        run(stop)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
