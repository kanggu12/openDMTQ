"""opendmtq: the one command for running an OpenDMTQ server."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time

from . import backup, checks, db, discover, ended, env, game, https, look, ports, signin, system
from .system import DATA, ENV_FILE, ROOT, count, die, ok, step, warn


def require_host():
    """PUBLIC_HOST from .env, or stop with the fix."""
    host = env.load(ENV_FILE).get("PUBLIC_HOST", "")
    if not host:
        die(env.not_set_up())
    problem = env.check_host(host)
    if problem:
        die(f"{problem}; run ./opendmtq setup")
    return host


# The commands that do their work before the setup too: those that begin a server here, bring one's data here, look at what is missing
# or at the backups, or take it all away.
BEFORE_SETUP = ("setup", "import", "restore", "expose", "backups", "doctor", "uninstall")
# Those that need no Docker: they read this folder alone, or (doctor) say what is wrong with it among the rest.
WITHOUT_DOCKER = ("backups", "doctor", "firewall")
# Those that only show a setting where they are given none.
SHOWS = {"host": "address", "name": "name", "port": "port"}


def require(args):
    """Before any command's own work: a server that is set up, and a Docker that can be used, where the command needs them. Each is
    said in the same words whatever was asked, and nothing is begun without them."""
    # Another deployment, by its address (check --url): nothing here is asked.
    if args.command == "check" and args.url:
        return
    if args.command not in BEFORE_SETUP and not env.load(ENV_FILE).get("PUBLIC_HOST"):
        die(env.not_set_up())
    if args.command in WITHOUT_DOCKER or (args.command in SHOWS and getattr(args, SHOWS[args.command]) is None):
        return
    system.require_docker()


def ensure_env(host=None, quiet=False, reset=None, adopt=True, retry="./opendmtq setup"):
    """Make sure .env has a usable PUBLIC_HOST; detect it when not given. Returns it.

    A given address must be a LAN address, and the server then listens on its port (the one it has
    now when it names none). Internet addresses go through `expose`, which also sets up what they need.

    reset: settings to write together with the address (expose --off). The address is chosen as if
    they were in .env already, and nothing at all is written when none can be chosen: a .env left
    without an address stops every command, ./opendmtq down included.
    adopt: whether a saved LAN address that this machine no longer uses may be replaced (setup asks).
    Import and restore only say so: moving the server also needs a new app, which `host` builds.
    retry: the command to run again with --host when the address must be given by hand.
    """
    values = env.load(ENV_FILE)
    # As if already written (see reset).
    values.update(reset or {})
    current = values.get("PUBLIC_HOST", "")
    detected = env.detect_host()
    moved = False
    if host:
        problem = env.check_host(host)
        if problem:
            die(problem)
        if not env.is_lan_only(host):
            die(f"{host} is not a local network address. To reach the server from the internet, run "
                f"./opendmtq expose {env.split(host)[0]} instead: it also forwards one port, sets a password "
                "for the app download and keeps the admin pages off the internet")
        # Swapping only the address would keep the exposed port and protections for a LAN address.
        if current and not env.check_host(current) and not env.is_lan_only(current):
            die(f"the server is exposed to the internet as {current}. To go back to the local network, "
                "run ./opendmtq expose --off (then ./opendmtq host <address> for another LAN address)")
        # Without a port, on the port the server has now: for a new one 8791, or the first free one after it when
        # another program has it (not this server itself, whose .env is gone). Port 80 only when named.
        port = env.listen_port(values)
        if (":" not in host and env.check_host(current) and not values.get("LISTEN_PORT") and system.port_busy(port)
                and not system.edge_holds(port)):
            taken = port
            port = system.free_port(port + 1)
            moved = True
            ok(f"port {taken} is taken on this machine: this server uses {port}")
        chosen = env.join(*env.split(host)) if ":" in host else env.join(host, port)
    else:
        # A detected address carries the port the server listens on: for a server set up for the first time, 8791 unless
        # that is taken (another copy of this server, another program), then the first free one after it.
        port = env.listen_port(values)
        # (Not by this server itself, whose .env is gone.)
        if (detected and env.check_host(current) and not values.get("LISTEN_PORT") and system.port_busy(port)
                and not system.edge_holds(port)):
            taken = port
            port = system.free_port(port + 1)
            moved = True
            ok(f"port {taken} is taken on this machine: this server uses {port}")
        found = env.join(detected, port) if detected else None
        chosen = (current if not env.check_host(current) else None) or found
        # A saved LAN address that no longer matches this machine (DHCP change, copied example file).
        # A host name (exposed to the internet) is the user's choice and is left alone; so is a WSL
        # NAT address detected under Docker Desktop, which phones never use.
        if (chosen == current and env.is_lan_only(current) and detected and detected != env.split(current)[0]
                and not env.wsl_nat_address(detected) and not env.has_address(env.split(current)[0])):
            new = env.join(detected, env.split(current)[1])
            warn(f".env says PUBLIC_HOST={current}, but this machine now uses {detected}")
            if not adopt:
                # Keep the address; moving the server is a command of its own.
                print(f"  To move the server there (with a new app for the phones): ./opendmtq host {new}")
            elif sys.stdin.isatty() and input(f"  Use {new} instead? [Y/n] ").strip().lower() in ("", "y", "yes"):
                chosen = new
    if not chosen:
        die(f"could not detect this machine's LAN address; pass it: {retry} --host 192.168.x.y")
    problem = env.check_host(chosen)
    if problem:
        die(problem)
    # An address given by hand is the owner's call (a home network may use 172.16.0.0/12 too).
    if not host and env.wsl_nat_address(env.split(chosen)[0]):
        die(f"{chosen} is WSL's private NAT address and phones cannot reach it. Add networkingMode=mirrored "
            "under [wsl2] in %UserProfile%\\.wslconfig, run `wsl --shutdown` in Windows, then retry. "
            "With Docker Desktop, which publishes ports on Windows itself, NAT mode works too: pass the "
            f"PC's Windows LAN address (ipconfig shows it): {retry} --host 192.168.x.y")
    # The reset settings go into the same write as the address.
    updates = dict(reset or {})
    if not values.get("TZ"):
        # Dates in app file names and the admin pages follow this machine's zone.
        updates["TZ"] = system.host_timezone()
    if chosen != current:
        updates["PUBLIC_HOST"] = chosen
    # An address given by hand brings its port, and so does a port chosen above: the server listens where phones will call.
    port = env.split(chosen)[1]
    if (host or moved) and env.listen_port(values) != port:
        updates["LISTEN_PORT"] = str(port)
    # Asked to start over (expose --off), or never written (a new server, or one set up before .env named its port):
    # whichever port was chosen is written, so compose publishes that one.
    if updates.get("LISTEN_PORT") == "" or not values.get("LISTEN_PORT"):
        updates["LISTEN_PORT"] = str(port)
    # Port 80 named in an address given by hand: the owner's own choice, kept at every start (env.leaves_80).
    if host and ":" in host and port == 80:
        updates[env.CHOSE_80] = "chosen"
    if updates:
        env.save(ENV_FILE, updates)
    if chosen != current:
        ok(f"PUBLIC_HOST={chosen} written to .env")
    elif not quiet:
        ok(f"PUBLIC_HOST {chosen}")
    if "LISTEN_PORT" in updates:
        ok(f"LISTEN_PORT={port} written to .env (the port in the address)")
    return chosen


def have_game_data():
    """True once the client data is imported: the client's patch folder with its manifest (data/content). Without it the
    game cannot start: it downloads the images of its screens from the server."""
    import glob
    return bool(glob.glob(os.path.join(DATA, "content", "web", "patch", "phone_new", "*", "android", "patch_new.csv.lz4")))


def song_count():
    """How many songs are imported (data/content/songs.json); 0 before any song import."""
    import json
    try:
        with open(os.path.join(DATA, "content", "songs.json"), encoding="utf-8-sig") as f:
            songs = json.load(f)
    except (OSError, ValueError):
        return 0
    return len(songs) if isinstance(songs, list) else 0


def has_base():
    base = os.path.join(DATA, "apk", "base")
    return os.path.isdir(base) and any(f.lower().endswith(".apk") for f in os.listdir(base))


def apk_manifest():
    """The newest build's manifest (data/apk/out/latest.json), or None."""
    import json
    try:
        with open(os.path.join(DATA, "apk", "out", "latest.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) and "host" in m else None


def apk_host():
    """Host the newest APK was built for, or None."""
    m = apk_manifest()
    return m["host"] if m else None


def wait_healthy(timeout=60):
    """Poll the portal until it reports healthy; returns its health dict or None."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        h = checks.health()
        if h and h.get("ok"):
            return h
        # One that ended by itself is not coming (RESTART is no): its own words say why (not_healthy).
        if system.container_state() == "exited":
            return None
        time.sleep(1)
    return None


def not_healthy(damaged=None):
    """Stop after wait_healthy() gave up, naming the part that is down. The check goes through the
    edge proxy (the public port): when that one stopped, the server's own log shows nothing wrong. damaged: what there is to say
    of a damaged database, where the start looked at it ("" for a whole one)."""
    edge = system.container_state("edge")
    if edge != "running":
        die(f"the edge proxy, which holds the public port, is {edge or 'not created'}; see ./opendmtq logs edge")
    start = system.last_start()
    if start is None:
        die("the server's container is not there; ./opendmtq up makes it")
    log = ended.end_of([said for _, said in start["log"]], "all of it: ./opendmtq logs")
    if start["ended"]:
        # A damaged file keeps it from starting: what puts the data back, in place of SQLite's words alone.
        if damaged is None:
            damaged = backup.damaged_words(next(iter(d for state, d in [backup.file_state()] if state == "damaged"), ""))
        if damaged:
            die(f"the server does not start: {damaged}")
    if not start["ended"]:
        die(f"the server did not become healthy within 60 s. {log}")
    # Its own words, where it stopped for a reason it knew; nothing else in its log is taken for one.
    words = ended.of_log(start["log"], start["code"])
    die(f"the server does not start: {words}" if words else
        f"the server ended ({ended.how(start['code'], start['memory'])}) and gave no reason. {log}")


def ensure_https(host):
    """Certificates for the HTTPS door (data/https), made or renewed for the address phones use.
    True when the server certificate changed (the edge reads it at start). Without certificates the
    server still runs; browsers then have plain HTTP only."""
    cert = os.path.join(DATA, "https", "serve", "server.crt")

    def current():
        try:
            with open(cert, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return None

    before = current()
    # What the tool did ("tls: certificates up to date", "tls: made a new ..."), as a line of the command's own; its whole
    # output where it failed.
    r = system.tool("tls", "--host", host, "--dir", "/data/https", capture=True)
    if r.returncode != 0:
        sys.stdout.write(r.stdout or "")
        sys.stderr.write(r.stderr or "")
        warn("could not make the HTTPS certificates (see above); the server runs with plain HTTP only")
    else:
        for line in (r.stdout or "").splitlines():
            if line.startswith("tls: "):
                ok(f"HTTPS: {line[len('tls: '):]}")
    return current() != before


def song_list():
    """The song list the server reads, made again (the songs tool): its lines in the command's own marks, an ok for what
    it made and a warning for each thing wrong with the game's files; its errors as they are. True when it was made."""
    r = system.tool("songs", capture=True)
    first = True
    for line in (r.stdout or "").splitlines():
        if line.startswith("song list: "):
            (ok if first else warn)(line)
            first = False
        elif line.strip():
            print(line, flush=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr or "")
    return r.returncode == 0


def restart_server():
    """Recreate the server and admin pages with the current .env; stop when the server does not
    come back."""
    # The song list first: after an import the server must offer what came in.
    if not song_list():
        die("could not prepare data/custom (see above)")
    ensure_https(env.load(ENV_FILE).get("PUBLIC_HOST", ""))
    # The owner's certificate held to its check again, for the address as it is now.
    https_commands().recheck()
    # The edge too: it reads the certificate when it starts.
    system.compose("up", "-d", "--force-recreate", "server", "admin", "edge")
    if not wait_healthy():
        not_healthy()


def on_loopback(values):
    """True when this PC reaches the server's one port on its loopback (checks.local_address): published on every address,
    or on a loopback one alone (BIND_ADDRESS). False for a port published on one other address (BIND_ADDRESS, a LAN
    address on a machine the internet reaches): a visit from this PC there comes from that address, and the server takes
    it for one from elsewhere (only its stack's gateway, through which Docker passes a visit to localhost, is the server
    PC's own)."""
    import ipaddress
    try:
        return ipaddress.ip_address(checks.local_address(values)).is_loopback
    except ValueError:
        # A name in BIND_ADDRESS, which Docker would refuse: no loopback to count on.
        return False


def admin_address(values):
    """host:port where this PC reaches the admin pages on the server's one port over plain HTTP, answered by the pages
    themselves, or None where it has no such door. Its loopback is one: a visit to localhost stays on plain HTTP and
    counts as the server PC's own (server/entrypoint.sh). A port published on one other address alone (BIND_ADDRESS) is
    none: there a visit on plain HTTP is sent to the HTTPS door while HTTPS works (a local network address; the
    redirect answers before the admin service is asked, and the server's own certificate is no Python's), or refused
    (the pages kept to the server PC on an internet address)."""
    if on_loopback(values):
        return f"{checks.local_address(values)}:{env.listen_port(values)}"
    return None


def admin_link(values):
    """The admin pages' address, to print: on the server's one port, at the address phones use on a local network; on
    an internet address over HTTPS when they are on the public port, else on this PC as localhost, never through a
    proxy; off where Docker hands the server every visit from one address (Docker Desktop, rootless Docker), or where
    the port is published on one other address than this PC's loopback (BIND_ADDRESS), with the way to have them."""
    host = values.get("PUBLIC_HOST", "")
    public = values.get("ADMIN_ON_PUBLIC_PORT", "yes") == "yes"
    if public and env.is_lan_only(host):
        return f"http://{host}/opendmtq/admin/"
    if public:
        return f"https://{env.https_address(host)}/opendmtq/admin/"
    kind = system.cannot_tell()
    if kind:
        return (f"off ({kind} cannot tell this PC's visits from the internet's; ./opendmtq expose "
                f"{env.split(host)[0]} --admin-public puts them on the public port over HTTPS)")
    if not on_loopback(values):
        return (f"off (the port is published on {values.get('BIND_ADDRESS')} alone, where a visit from this PC counts as "
                f"one from elsewhere; ./opendmtq expose {env.split(host)[0]} --admin-public puts them on the public port "
                "over HTTPS)")
    # On a loopback address of its own (BIND_ADDRESS=127.0.0.2), there; else localhost.
    local = checks.local_address(values)
    where = "localhost" if local == "127.0.0.1" else local
    return (f"http://{where}:{env.listen_port(values)}/opendmtq/admin/ on this PC (a visit through a proxy is one "
            "from elsewhere: --admin-public puts them on the public port over HTTPS)")


def admin_answers(values):
    """True once the admin pages answer: at the door this PC has to them (admin_address), else the admin service itself,
    asked from its own container."""
    door = admin_address(values)
    if door:
        return checks.http(f"http://{door}/opendmtq/admin/login")[0] == 200
    import subprocess
    r = subprocess.run(["docker", "exec", system.container("admin"), "python3", "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/opendmtq/admin/login', timeout=3)"],
                       capture_output=True, text=True)
    return r.returncode == 0


def address_lines(host, values, password=False):
    """The block `up` and the setup's end close with: the players' site, the admin pages and the owner's sign-in.
    password: the password itself, beside where it is kept (the setup's end, as a host install's first start and the
    Windows bundle's window show it); else only where it is kept."""
    if password and values.get("ADMIN_PASSWORD"):
        return look.address_block(f"http://{host}/", admin_link(values), values.get("ADMIN_USER") or "admin",
                                  password=values["ADMIN_PASSWORD"], where="kept as ADMIN_PASSWORD in .env")
    return look.address_block(f"http://{host}/", admin_link(values), values.get("ADMIN_USER") or "admin",
                              where="ADMIN_PASSWORD in .env")


def admin_sign_in(values):
    """Where the owner signs in to the admin pages on this PC, and with what: the one address `up`, `status` and the
    setup's end all name (on the server's one port, admin_link), and the ID and where its password is."""
    return f"{admin_link(values)}  (ID {values.get('ADMIN_USER') or 'admin'}, password: ADMIN_PASSWORD in .env)"


def open_firewall(port, internet, replaces=None):
    """Allow phones through the Windows firewall (replaces: the port this server used until now). On trouble, warn with the
    way to do it by hand: the rest of the command (setup, host, expose) still applies."""
    print("Windows will ask for administrator permission once.", flush=True)
    problem = system.run_firewall_script(port=port, internet=internet, replaces=replaces)
    if problem:
        warn(f"the Windows firewall was not opened: {problem}. Phones cannot connect until TCP {port} "
             "is allowed; ./opendmtq firewall tries again")
    else:
        scope = "from anywhere" if internet else "from the local network"
        ok(f"firewall rule in place: {system.firewall_rule_name(port)} ({scope})")


# ----------------------------------------------------------------------------- commands

# The admin pages' own port before 0.11.0 (compose published them on 127.0.0.1:8791): no longer read, taken out of .env.
OLD_ADMIN_KEYS = ("ADMIN_PORT", "ADMIN_BIND")


def leave_port_80():
    """A server whose one port is 80 without its owner having chosen it (env.leaves_80: set up before 0.11.0) moves to
    the port its admin pages had, 8791 unless the owner set another, as `port` moves one: LISTEN_PORT and the port in
    PUBLIC_HOST (a router's own port there stays, env.address_after_80), the app built for the new address at this start,
    the site's download page saying so. Returns the words that say it (this start says them once, status and the Server
    page once each, env.move_off_80_words), or None."""
    values = env.load(ENV_FILE)
    if env.check_host(values.get("PUBLIC_HOST", "")) or not env.leaves_80(values, env.listen_port(values)):
        return None
    old = values["PUBLIC_HOST"]
    # A data/state another user owns (an earlier run with sudo): the way to take it back, before anything moves. The move
    # would otherwise be half made: .env on the new port, and nothing noted to say it at the start, by status and on the
    # Server page, nor for the site's download page to tell players of the new app.
    owner = system.data_owner_problem()
    if owner:
        die(owner)
    # Free, or held by this copy's own admin pages on their port of their own before 0.11.0, which go below.
    port = env.port_after_80(values, lambda p: not system.port_busy(p) or system.admin_holds(p))
    new = env.address_after_80(old, port)
    # The notes first, .env after: when they cannot be written, nothing has moved, and the next start moves it.
    try:
        env.note_move_off_80(os.path.join(DATA, "state"), old, new, port=port)
    except OSError as e:
        die(f"the move off port 80 could not be noted in data/state ({e.strerror or e}); nothing moved yet. "
            "./opendmtq up moves it once data/state can be written")
    env.save(ENV_FILE, {"PUBLIC_HOST": new, "LISTEN_PORT": str(port)})
    # Their old container holds the port the edge now takes (127.0.0.1:ADMIN_PORT): it goes first, made again by up.
    if system.admin_holds(port):
        system.compose("rm", "-sf", "admin")
    return env.move_off_80_words({"to": port, "address": new}, start=True)


def cmd_up(args):
    # A Docker Compose this server's compose.yaml needs, before anything changes (2.20 or newer: system.COMPOSE_OLDEST).
    system.require_compose()
    # Off port 80 first, while .env still names the admin pages' old port (the one it moves to).
    moved = leave_port_80()
    host = require_host()
    # A server set up before 0.11.0: its admin pages are on the server's one port now, and nothing answers on their old
    # one; the lines that named it go, so that nobody looks for them there.
    env.drop(ENV_FILE, OLD_ADMIN_KEYS)
    # The wordmark with this copy's version, once (setup shows it first and comes here after).
    look.banner(system.code_version())
    if moved:
        for line in moved:
            ok(line)
        # The rule for phones on WSL follows the server's port, as `port` moves it (a router's own port in the address
        # is the router's); --no-firewall (up's, or the setup's that comes here) leaves Windows' firewall alone.
        if env.is_wsl() and not getattr(args, "no_firewall", False):
            open_firewall(env.listen_port(env.load(ENV_FILE)), internet=not env.is_lan_only(host), replaces=80)
    if not have_game_data():
        die("no client data yet; run ./opendmtq import <folder with your game files>")
    # The port before anything is built or started for it.
    problem = system.port_problem()
    if problem:
        die(problem)
    # Folders the containers mount must exist and belong to the user they run as, not be created by
    # docker as root; and after a run with sudo they may belong to another user.
    system.make_data_dirs()
    owner = system.data_owner_problem()
    if owner:
        die(owner)
    system.note_images()
    # The two images, once each: the app builder and the admin pages run the tools image. (Built for each of them, the same programs
    # became three images, two of which gave up their name at once, at every start.)
    system.build("server", "tools", profile="tools")
    # A network database (DATABASE_URL) that does not answer is said in the Database group's words before anything
    # starts on it; SQLite's file the server's start makes or upgrades itself.
    problem = database_problem()
    if problem:
        die(f"the database cannot be used: {problem}. The server keeps its data there (DATABASE_URL in .env); "
            "./opendmtq db says more")
    # The SQLite file gone while the server had one (its backups, its key or its app beside it): the start goes on, the
    # server's own start making a new, empty one, and says so, here and on the admin pages' Status page.
    gone = backup.database_gone()
    # A server that ran on without its file (gone by hand, or with a disk) is one compose's up leaves as it is: it is
    # started again below. A stopped one makes the new database at the one start up gives it.
    ran_on = gone is not None and system.container_state() == "running"
    if gone is not None:
        backup.note_lost(gone)
        warn(f"the database data/state/dmtq.db3 was {'empty' if os.path.exists(backup.DB) else 'gone'}: the server starts with a new, empty one. " +
             (f"The newest backup, {gone}, holds the data from before: ./opendmtq restore {gone} puts it back"
              if gone else "No backup of this server's is here to restore it from"))
    # The song list the server reads (shipped plus songs added on the admin page), rebuilt every time
    # so re-imported game files are picked up. Quick: only missing thumbnails are made.
    if not song_list():
        die("could not prepare data/custom (see above)")
    # The SQLite file looked at before anything uses it: an older release's is kept as it is before the server's start changes its
    # tables; a damaged one is said at the end, as a server may well run on the rest of it.
    damaged = db.before_start(ComposePlace())
    renewed = ensure_https(host)
    # The owner's certificate held to its check again before the edge starts with it: one that
    # ended or changed since its check is never answered with.
    owners = https_commands().recheck()
    # An admin password, created once.
    if not env.load(ENV_FILE).get("ADMIN_PASSWORD"):
        import secrets
        env.save(ENV_FILE, {"ADMIN_PASSWORD": secrets.token_urlsafe(12)})
    # The builder's status file and log keep earlier runs: this run's are the ones from now on.
    since = time.time()
    system.compose("up", "-d", "--quiet-pull", "server", "builder", "admin", "edge")
    if ran_on and not renewed:
        # Only the server's own start makes the new database it was said to start with (a renewed certificate starts it
        # again below anyway).
        system.compose("up", "-d", "--no-deps", "--force-recreate", "server")
    if renewed:
        # A running edge keeps the certificate it started with; the server offers the new authority.
        system.compose("up", "-d", "--force-recreate", "server", "edge")
    elif owners:
        # The edge answers with another certificate than it should now: its start picks the one it should.
        system.compose("up", "-d", "--no-deps", "--force-recreate", "edge")
    h = wait_healthy()
    if not h:
        not_healthy(damaged)
    ok(f"server up: http://{host}/  ({h['songs']} songs, {h['players']} players)")
    if damaged:
        warn(damaged)
    if not checks.https_problem(host):
        address = f"https://{env.https_address(host)}/"
        # The owner's certificate, said as it is (and its end ahead of time); else the server's own.
        lines = https.owner_door_lines(DATA, address)
        if lines:
            for kind, line in lines:
                (ok if kind == "ok" else warn)(line)
        else:
            ok(f"HTTPS on the same port: {address}  (own certificate: browsers warn once; a phone that installs "
               f"http://{host}/ca.crt does not; its fingerprint: ./opendmtq doctor)")
    values = env.load(ENV_FILE)
    # The admin service starts a few seconds after the server; wait so the link works at once (at this PC's door to
    # them on its loopback, or the service itself where the port is published on another address alone: BIND_ADDRESS).
    for _ in range(30):
        if admin_answers(values):
            break
        time.sleep(1)
    else:
        warn("admin pages are not answering yet; see ./opendmtq logs admin")
    # The addresses and the owner's sign-in, as status and the setup's end name them too.
    print()
    for line in address_lines(host, values):
        print(line)
    # An owner's ID the players' site does not take: said with the sign-in, as the admin pages' Status page says it.
    problem = env.owner_id_problem(values)
    if problem:
        warn(problem)
    # Every part runs on this version's images, the app builder too: those of the one before go.
    system.drop_old_images()
    wait_builder(since)
    if checks.app_lacks_runtime():
        warn(checks.no_runtime_notice())


def wait_builder(since=None):
    """Wait for the server-side app build and report its outcome; True when it built a new app.

    since: when this run of the builder was started (Unix seconds). Its status file
    (data/apk/out/build.json) and its container's log also hold earlier runs; only this one counts.
    """
    import subprocess
    r = subprocess.run(["docker", "wait", system.container("builder")], capture_output=True, text=True)
    status = checks.build_status()
    # Written before this run started: an earlier run's (this one could not write it). A few seconds
    # of slack for clocks that differ between the host and Docker's machine (Docker Desktop).
    if status and since is not None and status["time"] < since - 5:
        status = None
    state = (status or {}).get("state")
    if r.stdout.strip() != "0":
        # The builder's own reason, the one the admin pages and doctor show too.
        reason = status.get("error") if state == "failed" else None
        die("the app build failed" + (f": {reason}" if reason else "") + "; see ./opendmtq logs builder")
    if state == "done":
        # "file": this run made a new app; without it the app was already up to date.
        if status.get("file"):
            ok(f"app built: data/apk/out/{status['file']}")
            return True
        ok(f"app for http://{status.get('host')}/ is up to date")
        return False
    # No status from this run (a builder image from before build.json, or one that could not write it):
    # this run's own output, stdout only. The builder's complaints go to stderr, and docker logs would
    # put them after every line of stdout, as if they were the last thing it said.
    logs = subprocess.run(["docker", "logs", *(["--since", str(int(since) - 5)] if since else []), system.container("builder")],
                          capture_output=True, text=True)
    lines = [l for l in logs.stdout.splitlines() if l.startswith(("builder:", "done"))]
    last = lines[-1] if lines else ""
    if last.startswith("done"):
        # "done     data/apk/out/<file>"
        ok(f"app built: {last.split(None, 1)[-1]}")
        return True
    if last:
        # "builder: app for http://<address>/ is up to date"
        ok(last.removeprefix("builder: "))
    return False


def cmd_down(args):
    # Stop first: with nothing writing, a plain copy of the database is consistent, and an online
    # snapshot that fails (a large database, a full disk) cannot keep the server from stopping.
    # The parts that write stop; a database of this PC's own (the mariadb or postgres service) answers
    # until its backup is made, and everything goes after it, the backup made or not.
    system.note_images(stopping=True)
    system.compose("stop", "server", "admin", "builder", "edge")
    try:
        # Nothing has the database open now: its log goes into it.
        backup.one_file()
        path = backup.create("stop")
        if path:
            ok(f"backup {os.path.relpath(path, ROOT)}")
    finally:
        # Those of this PC's own database and cache with them, also one .env does not ask for any more.
        system.compose(*system.every_profile(), "down")


def cmd_restart(args):
    cmd_down(args)
    cmd_up(args)


def cmd_status(args):
    host = env.load(ENV_FILE).get("PUBLIC_HOST", "?")
    look.banner(system.code_version())
    state = system.container_state()
    # Label and value lines in one column, a state in its colour (look.rows).
    lines = [("server", (state, "ok") if state == "running" else (state or "not created", "warn"))]
    h = checks.health() if state == "running" else None
    if h:
        # The players as the database counts them; none to count where the server answers without its database.
        players = h.get("players")
        lines += [("address", f"http://{h['host']}/"), ("content", f"{h['songs']} songs, patch {h['patch']}"),
                  ("players", str(players) if players is not None else ("not known: no database answers", "warn"))]
        # The sign-in services that people cannot sign in with now; the others say nothing here.
        lines += [("sign-in", (f"{name}: {says}", "warn")) for name, says in checks.signin_attention(h)]
    m = apk_manifest()
    apk = m["host"] if m else None
    note = ""
    if apk and apk != host:
        note = "  (STALE: run ./opendmtq apk)"
    elif m and checks.key_problem(m):
        note = "  (signing key problem: see ./opendmtq doctor)"
    lines.append(("apk", (f"{'built for ' + apk if apk else 'not built'}{note}", "warn" if note or not apk else "ok")))
    # The builder's last run for this address failed: `up` stops on it, and players may be told to
    # ask the owner. Also when an earlier app is still offered.
    failed = checks.build_problem(host) if host != "?" else None
    if failed:
        lines.append(("build", (f"FAILED: {failed} (./opendmtq logs builder)", "bad")))
    files = backup.listing()
    lines.append(("backups", f"{len(files)}{', newest ' + files[0] if files else ''}"))
    # Where the data is, from the settings alone (./opendmtq db asks the database itself): SQLite's file, or the
    # database's address without its password.
    # (Its file gone while the server had one: said as such, with the backup that holds its data.)
    gone = backup.database_gone()
    damaged = backup.damaged_words() if state != "running" else ""
    lines.append(("database", (damaged.removeprefix("the database is "), "bad") if damaged else
                  database_line(env.load(ENV_FILE)) if gone is None else
                  f"missing: the newest backup, {gone}, holds its data (./opendmtq restore {gone} puts it back)" if gone
                  else "missing, and no backup of this server's is here to restore it from"))
    # Where to sign in on this PC, as up and the setup's end say it: once there is a server to sign in to.
    if host != "?":
        lines.append(("admin", admin_sign_in(env.load(ENV_FILE))))
    for line in look.rows(lines):
        print(line)
    # A move off port 80 at the first start of this version, said here once too.
    moved = env.move_off_80_unsaid(os.path.join(DATA, "state"), "status")
    if moved:
        first, *rest = env.move_off_80_words(moved)
        print("\n" + " ".join([first + "."] + rest))


def database_line(values):
    """The database the settings name, for status: SQLite's file, or DATABASE_URL without the password it may hold."""
    import re
    url = (os.environ.get("DATABASE_URL") or values.get("DATABASE_URL") or "").strip()
    if not url or url.lower().startswith("sqlite"):
        return "SQLite, a file on this PC (data/state/dmtq.db3)"
    # user:password@ as user@, and the options after "?" left out (a file's path or a time limit says nothing here).
    return re.sub(r"(://[^:@/]*):[^@]*@", r"\1@", url.split("?", 1)[0])


def cmd_logs(args):
    extra = ["-f"] if args.follow else []
    # A database's or the cache's service is under a profile of its name: named, so that compose knows it.
    profile = ["--profile", args.service] if args.service in system.BACKING else []
    try:
        system.compose(*profile, "logs", "--tail", str(args.tail), *extra, args.service, check=False)
    except KeyboardInterrupt:
        # Ctrl-C is how following ends.
        print()
    return 0


def cmd_import(args):
    src = os.path.abspath(os.path.expanduser(args.path))
    if not os.path.exists(src):
        die(f"{src} does not exist")
    # compose needs PUBLIC_HOST to parse the file at all. A saved address is kept even when this
    # machine now uses another one: the server would move without a new app (`host` does both).
    ensure_env(quiet=True, adopt=False)
    os.makedirs(os.path.join(DATA, "apk", "base"), exist_ok=True)
    # The client data unless --no-game-data, the song data with --songs; with --check only what each file is.
    extra = {"IMPORT_FROM": src, "IMPORT_SONGS": "yes" if getattr(args, "songs", False) else "no",
             "IMPORT_GAME": "no" if getattr(args, "no_game_data", False) else "yes"}
    checking = getattr(args, "check", False)
    if checking:
        extra["IMPORT_CHECK"] = "yes"
    names = getattr(args, "names", None)
    inside = os.path.relpath(src, DATA)
    if names:
        # Only these files in the folder (what setup's search matched), not everything else there:
        # other archives would be opened and other clients imported. No file name holds a "/".
        extra["IMPORT_ONLY"] = "/".join(names)
    elif not inside.startswith(".."):
        # A folder inside data/ (data/server of an earlier OpenDMTQ) is read where it is: its files are linked into
        # data/content instead of copied, on the same disk.
        extra["IMPORT_DATA"] = inside
    elif os.path.isfile(src) or os.path.basename(os.path.normpath(src)) == "DMQ":
        # A single file is imported by mounting its folder and naming the file. So is the songs' folder itself (DMQ):
        # the jackets (viewImg) and the song list (_info) are beside it, in the folder mounted.
        extra.update({"IMPORT_FROM": os.path.dirname(os.path.normpath(src)), "IMPORT_ONLY": os.path.basename(os.path.normpath(src))})
    # What it says it reads, by the path on this PC: the container sees the folder as /in (IMPORT_SHOWN, importer.py).
    extra["IMPORT_SHOWN"] = extra["IMPORT_FROM"]
    # In its own service: 7-Zip opens the owner's archives there, out of sight of the keys, the
    # backups, the database and what phones download (compose.yaml, service "importer").
    r = system.tool("importer", extra_env=extra, as_invoker=True, service="importer")
    if r.returncode == 1:
        die("nothing usable was found there (see the lines above)")
    if r.returncode != 0:
        die("the import failed (see the error above)")
    if checking:
        return
    # The song list and the client's tables follow what came in at once; the app for phones is rebuilt at the next up.
    if system.container_state() == "running":
        restart_server()


def cmd_apk(args, show_qr=True):
    host = require_host()
    name = getattr(args, "base", None)
    if name:
        # The choice is kept as BASE_APK: the builder at every start, the admin pages and later builds
        # then use the same client, instead of stopping on the others in data/apk/base or going back
        # to another one without a word.
        folder = os.path.join(DATA, "apk", "base")
        if os.sep in name or not os.path.isfile(os.path.join(folder, name)):
            there = sorted(f for f in os.listdir(folder) if f.lower().endswith(".apk")) if os.path.isdir(folder) else []
            die(f"{name}: no such file in data/apk/base; there: {', '.join(there) or 'nothing'}")
        env.save(ENV_FILE, {"BASE_APK": name})
        ok(f"BASE_APK={name} written to .env")
    # Same builder the server runs on start, forced; it records its outcome in build.json.
    r = system.tool("builder", "--force")
    if r.returncode != 0:
        die("APK build failed (see above)")
    if show_qr:
        where = "same Wi-Fi" if env.is_lan_only(host) else "from anywhere"
        print(f"\nOn the phone, open http://{host}/ ({where}), sign in and tap Download app (.apk), or scan:", flush=True)
        system.tool("qr", f"http://{host}/")


def cmd_qr(args):
    host = require_host()
    system.tool("qr", f"http://{host}/")


def cmd_host(args):
    values = env.load(ENV_FILE)
    current = values.get("PUBLIC_HOST", "")
    if not args.address:
        detected = env.detect_host()
        print(f"PUBLIC_HOST {current or '(unset)'}; this machine uses {detected or '?'}")
        return
    port = env.listen_port(values)
    if args.address == current and env.split(current)[1] == port:
        ok(f"PUBLIC_HOST is already {current}")
        return
    moved = ensure_env(args.address) != current
    # The server's URLs depend on the address, and LISTEN_PORT on the port.
    if system.container_state() == "running":
        restart_server()
    # The client's literals depend on the address only.
    if moved:
        cmd_apk(args)
    new_port = env.listen_port(env.load(ENV_FILE))
    if env.is_wsl() and new_port != port:
        open_firewall(new_port, internet=False, replaces=port)
    signin_moved(current)
    if moved:
        # What happens to the phones: the new app goes over theirs, which keeps each device's account.
        print("\nPhones install the new app over the old one, which keeps each device's account.")


def cmd_port(args):
    """Show the server's one port, or move the server to another (LISTEN_PORT, and the port in PUBLIC_HOST): from the next
    start, with the app built again for the new address, which the site's download page then tells players to install. A
    port another program holds is refused, in words."""
    values = env.load(ENV_FILE)
    current = values.get("PUBLIC_HOST", "")
    if env.check_host(current):
        die(env.not_set_up())
    now = env.listen_port(values)
    if args.port is None:
        print(f"port {now}: the game, the players' site (http://{current}/), the admin pages and the API")
        return
    if not 1 <= args.port <= 65535:
        die("a port is a number from 1 to 65535")
    if args.port == now:
        ok(f"the server is on port {now} already")
        return
    # This copy's own edge holds the port it serves now; any other program's port is refused.
    busy = system.port_busy(args.port)
    serving = busy and system.edge_holds(args.port)
    if busy and not serving:
        die(f"{ports.words(args.port, 'taken', system.port_holder(args.port))}; choose another")
    # A router's own port in an internet address stays, with the app phones have (env.port_move).
    new, stays, router = env.port_move(current, now, args.port)
    # Port 80 by the owner's own choice: kept at every start (a server only set up on it before 0.11.0 moves off it).
    env.save(ENV_FILE, {"PUBLIC_HOST": new, "LISTEN_PORT": str(args.port),
                        **({env.CHOSE_80: "chosen"} if args.port == 80 else {})})
    if args.port != 80:
        env.drop(ENV_FILE, (env.CHOSE_80,))
    if serving:
        # It is still on it, as a move waits for its next start: the move taken back.
        ok(f"the server stays on port {args.port}: http://{new}/")
    elif stays:
        ok(f"the server moves to port {args.port} at its next start; its address stays http://{new}/")
    else:
        ok(f"the server moves to port {args.port} at its next start: http://{new}/")
    # The rule for phones on WSL follows the port now: the next start needs it.
    if env.is_wsl():
        open_firewall(args.port, internet=not env.is_lan_only(new), replaces=now)
    if serving:
        return
    if stays:
        lines = ["./opendmtq restart (or up) starts it there; phones keep the app they have."]
    else:
        lines = ["./opendmtq restart (or up) starts it there and builds the app for the new address.",
                 "Players install the new app over the old one, which keeps each device's account; the site's download "
                 "page says so."]
    if router:
        lines.append(router)
    print()
    for line in lines:
        print(line)
    signin_moved(current)


def cmd_password(args):
    """Change the owner's password (ADMIN_PASSWORD in .env), which with the owner's ID (ADMIN_USER) opens the admin pages
    and the players' site: typed twice on a terminal, or one made when nothing is typed or there is no terminal (a
    script). The admin pages take it when they start, so a running admin service is started again with it; the owner's
    sign-ins made with the old one end, as on the Server page."""
    import getpass
    import re
    import secrets
    values = env.load(ENV_FILE)
    if env.check_host(values.get("PUBLIC_HOST", "")):
        die(env.not_set_up())
    new = ""
    # On a terminal: the new password, hidden as it is typed, then again; Enter alone has one made.
    if sys.stdin.isatty():
        new = getpass.getpass("New password for the admin pages (Enter to have one made): ")
        if new:
            if not re.fullmatch(env.OWNER_PASSWORD, new):
                die("a password here is 10 to 64 characters, without spaces, quotes, $, #, \\ or `")
            if getpass.getpass("The same again: ") != new:
                die("the two passwords are not the same; nothing changed")
    made = not new
    # Sixteen letters, digits, - and _, as setup makes the first one.
    new = new or secrets.token_urlsafe(12)
    env.save(ENV_FILE, {"ADMIN_PASSWORD": new})
    user = values.get("ADMIN_USER") or "admin"
    if system.container_state("admin") == "running":
        # The admin service reads the password from its environment at its start: a new container with the new one. The
        # owner's sign-in for the players' site is written again as it starts.
        system.compose("up", "-d", "--force-recreate", "admin")
        ok(f"the owner's password is changed: ID {user}, for the admin pages and the players' site")
    else:
        ok(f"the owner's password is changed: ID {user}, from the server's next start (./opendmtq up)")
    if made:
        print(f"\nThe new password: {new}  (kept as ADMIN_PASSWORD in .env)")


def cmd_name(args):
    values = env.load(ENV_FILE)
    current = values.get("SERVER_NAME", "")
    if args.name is None:
        print(f"SERVER_NAME {current or '(unset: the address)'}; on phones the app is TECHNIKA Q (name)")
        return
    name = args.name.strip()
    if len(name) > 80 or not name.isprintable() or any(c in name for c in "\"'$`\\#"):
        die("the name must be at most 80 printable characters, without quotes, $, # or backslashes")
    if name == current:
        ok(f"SERVER_NAME is already {name or '(unset)'}")
        return
    env.save(ENV_FILE, {"SERVER_NAME": name})
    # The portal shows the name, and the app carries it.
    if system.container_state() == "running":
        restart_server()
    cmd_apk(args)
    # What happens to the phones: the new app goes over theirs, which keeps each device's account.
    print("\nPhones install the new app over the old one, which keeps each device's account.")


def cmd_check(args):
    if args.url:
        # Another deployment (a Kubernetes router, say): check it instead of the local container.
        checks.OTHER = args.url.rstrip("/")
    elif system.container_state() != "running":
        die("the server is not running; ./opendmtq up")
    failures = checks.end_to_end()
    print(f"\nRESULT: {'PASS' if not failures else f'FAIL ({failures})'}")
    return 1 if failures else 0


def cmd_doctor(args):
    failures = checks.doctor()
    if failures:
        print(f"\n{failures} problem(s) above.")
    elif checks.EXTERNAL_UNTESTED:
        print("\nAll good here; reachability from the internet was not tested (see the warning).")
    else:
        print("\nAll good.")
    return 1 if failures else 0


def cmd_backup(args):
    path = backup.create("manual")
    if not path:
        die("no database yet (it is created on the first ./opendmtq up)")
    ok(f"backup {os.path.relpath(path, ROOT)}")


def cmd_backups(args):
    files = backup.listing()
    print("\n".join(files) if files else "no backups yet")


def rebuild_with_restored_key():
    """Phones' apps are signed with the restored key: have the builder sign the app the server
    offers with it too (it rebuilds when the key changed), so it installs over theirs."""
    if not has_base():
        print("  The first app build (./opendmtq setup) signs with the restored key, so the app installs "
              "over phones' existing one.")
        return
    if system.tool("builder").returncode != 0:
        die("the app could not be rebuilt with the restored key (see above); fix that, then ./opendmtq apk")
    ok("the app the server offers is signed with the restored key; phones install it over theirs")


def cmd_restore_key(args):
    """restore --key-only: the backup's signing key alone in place of this server's (backup.restore_key), the database,
    the added songs and the settings as they are, the server left running; then the app the server offers built again
    with it, as after a whole restore with the key."""
    path = backup.locate(args.name, database=False)
    kept = backup.restore_key(path)
    ok(f"the signing key of {os.path.basename(path)} is in place; the database and the rest stay as they were")
    if kept:
        ok(f"the key in place before it is kept in {os.path.relpath(kept, ROOT)}")
    rebuild_with_restored_key()
    return 0


def cmd_restore(args):
    if getattr(args, "key_only", False):
        if args.with_key:
            die("--key-only and --with-key are two different restores: --key-only puts back the signing key alone, "
                "--with-key the database with the key")
        return cmd_restore_key(args)
    # The archive first: a misspelt name must change nothing (and push no backup out).
    path = backup.locate(args.name)
    # compose needs PUBLIC_HOST even to run the copy job (a new machine may not have run setup yet).
    # A saved address is kept: the server is only stopped and started again, with its old settings.
    ensure_env(quiet=True, adopt=False)
    running = system.container_state() == "running"
    # A damaged database is no backup, and the restore keeps it beside the one that takes its place.
    state, why = backup.file_state()
    if state in ("denied", "unknown"):
        # It holds everything still, whatever keeps it from being read now.
        die(system.data_owner_problem() or f"the database in place cannot be read ({why or 'no right to'}); nothing changed")
    # Safety copy of what is about to be replaced; the pruning keeps the archive being restored.
    saved = backup.create("before-restore", protect=path) if state == "ok" else None
    if saved:
        ok(f"current state saved as {os.path.relpath(saved, ROOT)}")
    if running:
        system.compose("stop", "server")
    back = True
    try:
        key, known = backup.restore(path, with_key=args.with_key)
        # The database is the backup's now: a start's note that it was gone has done its work.
        backup.clear_lost()
        if known.get("aside"):
            # (What it held of today's cannot be told: a token revoked since the backup is one of the things to look at.)
            ok(f"the damaged database is kept as data/state/{known['aside']}. The accounts, API tokens and webhooks are the backup's")
        ok(f"restored {os.path.basename(path)}" + (" and its signing key" if key else ""))
        for line in backup.kept_words(known, ComposePlace.cli):
            warn(line)
    finally:
        # Whatever happened, leave the server as it was found.
        if running:
            system.compose("start", "server")
            back = wait_healthy() is not None
            if not back:
                warn("the server did not become healthy within 60 s after the restore; see ./opendmtq logs")
    if key:
        rebuild_with_restored_key()
    if not running:
        print("./opendmtq up starts the server with it")
    return 0 if back else 1


# ----------------------------------------------------------------------------- the server's life: repair, data, uninstall
# The admin pages' Server page names these commands: in containers it cannot rebuild the images, delete the game files it
# only reads, or remove the containers it runs in.

# Where the tools container sees each part of the server's data (compose.yaml, service "tools": data/ is /data there), for
# opendmtq_tools.server_data and opendmtq_tools.repair.
TOOLS_PATHS = {"OPENDMTQ_DB": "/data/state/dmtq.db3", "OPENDMTQ_APK": "/apk", "OPENDMTQ_BACKUPS": "/data/backups",
               "OPENDMTQ_CUSTOM": "/custom", "OPENDMTQ_LOGS": "/data/state/logs", "OPENDMTQ_CONTENT": "/data/content"}

# The parts of the data, in the Server page's order (tools/opendmtq_tools/server_data.py PARTS).
DATA_PARTS = ("database", "recordings", "songs", "apps", "backups", "logs", "game")

# The repair's status for a database that is gone while the server had one (tools/opendmtq_tools/repair.py
# DATABASE_MISSING: the two packages do not import each other).
REPAIR_DATABASE_MISSING = 3


def tools_env(**more):
    """What the tools' modules that read the server's data are given (the repair, the data's parts): where each part is
    in the tools container, and the server's database (DATABASE_URL and its password, as the database's steps get them),
    so that they read the database the server uses."""
    return dict(TOOLS_PATHS, **ComposePlace().environ(), **more)


def typed_yes(word, question):
    """True when the person types word at the question (a terminal only: a script passes --yes)."""
    if not sys.stdin.isatty():
        die(f"{question} Run it in a terminal to answer, or add --yes")
    try:
        return input(f"{question} Type {word} to go ahead: ").strip().lower() == word
    except EOFError:
        return False


def program_files_changed():
    """The program's tracked files that differ from the commit (a clone: git knows them), or None where git cannot say."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", ROOT, "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [line[3:] for line in r.stdout.splitlines() if line.strip()]


def cmd_repair(args):
    """Checks and repairs the server: its folders and their owner, the images (built again from this folder), the HTTPS
    certificates, the database's integrity, the owner's sign-in for the players' site, the song list; then the server
    started again with all of it, and the phone app built when it has to be."""
    host = require_host()
    system.make_data_dirs()
    owner = system.data_owner_problem()
    if owner:
        die(owner)
    # The folders said in place once, by the repair's own look at them below.
    changed = program_files_changed()
    if changed:
        warn(f"files changed from this folder's commit: {', '.join(changed[:8])}{' ...' if len(changed) > 8 else ''}"
             " (git checkout -- <file> puts one back)")
    elif changed == []:
        ok("program files as the commit has them")
    system.note_images()
    system.build("server", "tools", profile="tools")
    ok("images built from this folder")
    ensure_https(host)
    # The owner's certificate held to its check again before the edge starts with it.
    https_commands().recheck()
    # The steps that look at the data, in the tools container as the admin pages run them.
    values = env.load(ENV_FILE)
    extra = tools_env(ADMIN_USER=values.get("ADMIN_USER", ""), ADMIN_PASSWORD=values.get("ADMIN_PASSWORD", ""))
    status = system.tool("repair", container_env=extra).returncode
    if status == REPAIR_DATABASE_MISSING:
        # The database is gone while the server had one: a start now would make a new, empty one in its place, and nothing
        # would show it was gone. The server is left as it is. The repair's own line above named the backup of this
        # server's that holds its data and the restore that puts it back, or that there is none: this adds the server's
        # state alone, the loss said once.
        newest = backup.newest_good()
        if system.container_state() == "running":
            # Gone under a running server (by hand, a disk): it answers without its database until that backup is restored,
            # which stops it and starts it again with the data.
            die(("until that backup is restored, " if newest else "") + "the server runs without its database: its "
                "players cannot sign in, and the site does not open")
        die("the server was not started: its start would make a new, empty database in the missing one's place"
            + ("; ./opendmtq up starts it with the data once that backup is restored" if newest else ""))
    # Every part again, with the images and certificates as they are now; the builder makes the app when it has to.
    since = time.time()
    system.compose("up", "-d", "--force-recreate", "server", "admin", "edge")
    system.compose("up", "-d", "builder")
    if not wait_healthy():
        not_healthy()
    ok("the server runs again")
    system.drop_old_images()
    wait_builder(since)
    return status


def cmd_delete_data(args):
    """Deletes parts of the server's data (a backup first unless --no-backup); without parts, lists them with their size."""
    import json as jsonlib
    require_host()
    unknown = [part for part in args.parts if part not in DATA_PARTS]
    if unknown:
        die(f"no such part: {', '.join(unknown)} (the parts: {', '.join(DATA_PARTS)})")
    if not args.parts:
        r = system.tool("server_data", "sizes", container_env=tools_env(), capture=True)
        try:
            sizes = jsonlib.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            die(f"the data could not be counted: {(r.stderr or r.stdout).strip()}")
        for part in DATA_PARTS:
            print(f"{part:<11} {sizes[part]['bytes'] / 1024 / 1024:>9.1f} MB")
        print("\n./opendmtq delete-data <part>... deletes those, a backup first.")
        return 0
    if "database" in args.parts:
        print(db.DELETE_DAMAGED if backup.file_state()[0] == "damaged" else db.DELETE_KEEPS)
    if not args.yes and not typed_yes("delete", f"Delete {', '.join(args.parts)} for good?"):
        die("nothing was deleted")
    keep = []
    if not args.no_backup:
        made = backup.create("before-delete")
        if made:
            ok(f"backup {os.path.relpath(made, ROOT)}")
            keep = ["--keep", os.path.basename(made)]
    # In the tools container, as the server's own files are seen there; while the server runs, as on the admin pages.
    status = system.tool("server_data", "delete", *args.parts, *keep, container_env=tools_env()).returncode
    if status != 0:
        die("not everything could be deleted (see above)")
    if "songs" in args.parts or "game" in args.parts:
        # The song list without them, read by the server at once.
        song_list()
    ok(f"deleted: {', '.join(args.parts)}")
    if "apps" in args.parts and system.container_state() == "running":
        # The app for players again, as at every start.
        since = time.time()
        system.compose("up", "-d", "builder")
        wait_builder(since)
    return 0


def remove_path_link():
    """The opendmtq command on the PATH (cli/install.sh put it there), when it is this folder's: without a password asked
    for, where sudo needs one it is said instead."""
    import subprocess
    for folder in ("/usr/local/bin", os.path.expanduser("~/.local/bin")):
        link = os.path.join(folder, "opendmtq")
        if not (os.path.islink(link) and os.path.realpath(link) == os.path.realpath(os.path.join(ROOT, "opendmtq"))):
            continue
        try:
            os.remove(link)
        except OSError:
            if subprocess.run(["sudo", "-n", "rm", "-f", link], capture_output=True).returncode != 0:
                warn(f"{link} stays (sudo rm {link} removes it)")
                continue
        ok(f"removed {link}")


def cmd_uninstall(args):
    """Removes this server: its containers and their network, the images built for it, the Windows firewall rule its setup
    made (WSL), the command on the PATH, and its folder (--keep-data: data/ and .env stay)."""
    import shutil
    import subprocess
    keep = bool(args.keep_data)
    what = "this server, keeping data/ and .env," if keep else "this server and all its data"
    if not args.yes and not typed_yes("uninstall", f"Remove {what} from this computer?"):
        die("nothing was removed")
    values = env.load(ENV_FILE)
    system.note_images()
    images = system.image_names()
    # The others it fetched, named while compose.yaml is here to say them, and the one the phones' runtime was built in, where it was.
    fetched = system.service_images() + (["opendmtq-arm32-dev:local"] if os.path.isdir(os.path.join(ROOT, "_work", "arm32")) else [])
    # The containers and their network: stopped and gone.
    system.compose(*system.every_profile(), "down", "--volumes", "--remove-orphans", check=False)
    ok("containers removed")
    if not keep:
        # What the containers wrote may not be this user's (an earlier run with sudo): removed from inside the server's
        # image, while it is still here.
        shutil.rmtree(DATA, ignore_errors=True)
        if os.path.exists(DATA):
            subprocess.run(["docker", "run", "--rm", "-u", "0", "-v", f"{DATA}:/d", "--entrypoint", "sh", images[0], "-c",
                            "rm -rf /d/* /d/.[!.]*"], capture_output=True)
            shutil.rmtree(DATA, ignore_errors=True)
    # An image that another copy of this server uses, or anything else on this machine, stays.
    for image in system.unused(dict.fromkeys(images + fetched)):
        if system.remove_images([image]):
            ok(f"removed the image {image}")
    # And whatever is left of the versions before.
    system.drop_old_images()
    # The Windows firewall rule the setup made under WSL, when there is one: Windows asks for permission to remove it.
    if env.is_wsl() and values.get("PUBLIC_HOST") and system.firewall_rule_exists(env.listen_port(values)):
        problem = system.run_firewall_script(port=env.listen_port(values), remove=True)
        if problem:
            warn(f"the Windows firewall rule stays: {problem}")
        else:
            ok(f"removed the firewall rule {system.firewall_rule_name(env.listen_port(values))}")
    remove_path_link()
    # The folder last: this command runs from it, which Linux and macOS allow.
    for name in os.listdir(ROOT):
        if keep and name in ("data", ".env"):
            continue
        path = os.path.join(ROOT, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    if keep:
        ok(f"removed the program from {ROOT}; data/ and .env stay there")
    else:
        try:
            os.rmdir(ROOT)
            ok(f"removed {ROOT}")
        except OSError:
            warn(f"{ROOT} is not quite empty: something else put files there")
    print("OpenDMTQ is uninstalled.")
    return 0


def cmd_firewall(args):
    if not env.is_wsl():
        die("the firewall command is for WSL on Windows; on Linux, open the port in your own firewall if you use one")
    values = env.load(ENV_FILE)
    host = values.get("PUBLIC_HOST", "")
    # The rule's scope follows the address; without one it would be opened from anywhere.
    if not args.remove and env.check_host(host):
        die(env.not_set_up())
    port = env.listen_port(values)
    internet = not env.is_lan_only(host)
    print("Windows will ask for administrator permission once.", flush=True)
    problem = system.run_firewall_script(port=port, internet=internet, remove=args.remove)
    if problem:
        die(problem)
    scope = "from anywhere" if internet else "from the local network"
    ok(f"firewall rule {'removed' if args.remove else 'in place'}: {system.firewall_rule_name(port)} ({scope})")


def forward_target(before):
    """This PC's LAN address, for the router's port forward, or None when it is not known. Never
    WSL's NAT address (WSL under Docker Desktop): no router reaches that one; the Windows address,
    which setup was given with --host, is the one."""
    detected = env.detect_host()
    if detected and not env.wsl_nat_address(detected):
        return detected
    # The LAN address the server had before it was exposed.
    if before and env.is_lan_only(before):
        return env.split(before)[0]
    return None


def port_to_expose(values):
    """(the port the server listens on, the one in its address) for an `expose` without --port: the ones it has, 8791 for
    a server not set up yet. Never port 80 that its owner did not choose, which its next start leaves anyway."""
    port, public = env.listen_port(values), None
    address = values.get("PUBLIC_HOST", "")
    set_up = not env.check_host(address)
    if set_up and env.leaves_80(values, port):
        port = env.port_after_80(values, lambda p: not system.port_busy(p) or system.admin_holds(p))
    elif not set_up and not values.get("LISTEN_PORT") and system.port_busy(port) and not system.edge_holds(port):
        # Not set up yet, and another program has 8791: the first free one after it, as the setup picks one.
        taken, port = port, system.free_port(port + 1)
        ok(f"port {taken} is taken on this machine: this server uses {port}")
    elif set_up and not env.is_lan_only(address):
        # Exposed already (another name, or --admin-public): a router's own port in the address stays.
        public = env.split(address)[1]
    return port, public or port


def cmd_expose(args):
    """Make the server reachable from the internet under a host name (DDNS or your domain)."""
    values = env.load(ENV_FILE)
    before = (values.get("PUBLIC_HOST", ""), env.listen_port(values))
    if not args.off and not args.name:
        die("give the host name that points at your public IP: ./opendmtq expose myhome.example.com")
    if args.off:
        # Back to the local network: no password, admin pages on the main port, the port the server had there before
        # it was exposed (LAN_PORT; without one, 8791 unless taken), and the address picked as setup picks it
        # (detected, or --host). All of it is written together, once an address is found: the exposed server keeps
        # running meanwhile, and a .env without an address would leave no command, ./opendmtq down included, able to
        # reach it.
        back = values.get(env.LAN_PORT, "")
        # Another program took it meanwhile: as for a new server.
        if back and int(back) != before[1] and system.port_busy(int(back)):
            back = ""
        lan = ensure_env(host=args.host, quiet=True, retry="./opendmtq expose --off",
                         reset={"PUBLIC_HOST": "", "LISTEN_PORT": back, "ADMIN_ON_PUBLIC_PORT": "yes"})
        env.drop(ENV_FILE, (env.LAN_PORT,))
        ok(f"back to the local network: http://{lan}/")
    else:
        port, public = (args.port, args.port) if args.port else port_to_expose(values)
        address = env.join(args.name, public)
        problem = env.check_host(address)
        if problem:
            die(problem)
        # From the local network: the port it had there, for the way back (expose --off).
        lan = {}
        if not env.check_host(before[0]) and env.is_lan_only(before[0]) and not env.leaves_80(values, before[1]):
            lan = {env.LAN_PORT: str(before[1])}
        # The admin pages: off the internet unless asked; on it, over the HTTPS door. Port 80 given with --port is the
        # owner's own choice, kept at every start.
        env.save(ENV_FILE, {"PUBLIC_HOST": address, "LISTEN_PORT": str(port),
                            "ADMIN_ON_PUBLIC_PORT": "yes" if args.admin_public else "no", **lan,
                            **({env.CHOSE_80: "chosen"} if args.port == 80 else {})})
        # The admin service of a server from before 0.11.0, on that port as its own: it goes first, made again by the start.
        if port != before[1] and system.admin_holds(port):
            system.compose("rm", "-sf", "admin")
        ok(f"PUBLIC_HOST={address}, listening on TCP {port}")
        ok("the site is for accounts made on the admin pages' Accounts page; nobody makes their own")
        if args.admin_public:
            ok(f"admin pages: https://{env.https_address(address)}/opendmtq/admin/ once HTTPS is up (own certificate, "
               "see docs/internet.md#https)")
        else:
            # Off where Docker hands the server every visit from one address of its own (Docker Desktop, rootless
            # Docker); else on this PC, not through a proxy (admin_link says each).
            ok(f"admin pages: {admin_link(env.load(ENV_FILE))}")
    values = env.load(ENV_FILE)
    after = (values["PUBLIC_HOST"], env.listen_port(values))
    # New settings: restart (the builder rebuilds the app when the address changed), open the
    # firewall, then say what is left to do.
    built = False
    if system.container_state() == "running" or have_game_data():
        restart_server()
        # This run of the builder, not an earlier one, is the one to report.
        since = time.time()
        system.compose("up", "-d", "builder")
        built = wait_builder(since)
    if env.is_wsl() and not args.no_firewall:
        open_firewall(after[1], internet=not env.is_lan_only(after[0]), replaces=before[1])
    if not args.off:
        if after != before:
            target = forward_target(before[0]) or "its LAN address; on Windows, ipconfig shows it"
            # A router's own port in the address goes to the port the server listens on.
            public = env.split(after[0])[1]
            forward = f"TCP {after[1]} to this PC" if public == after[1] else f"TCP {public} to TCP {after[1]} on this PC"
            print(f"\nNext, on the router(s): forward {forward} ({target}).\n"
                  "With chained routers, add the rule on each one (docs/internet.md).")
        print("\nCheck from outside: ./opendmtq doctor")
    signin_moved(before[0])
    if built:
        print("Phones install the new app over the old one, which keeps each device's account.")


def cmd_runtime(args):
    """The runtime that lets newer phones run the game and adds broadcasts on the others, and the app with it. The builder
    adds it by itself when there is none and after an update: this is for another try now, for the latest release's, or
    (--build) for one made here from this source."""
    if args.build:
        # The tools image's own copy would replace it at the next build, a moment after saying it is built.
        if env.load(ENV_FILE).get("OPENDMTQ_TOOLS_IMAGE"):
            die("this server runs a release's tools image, whose runtime would replace one made here. To make your own, take "
                "OPENDMTQ_TOOLS_IMAGE out of .env first")
        print("  Building it in a container. The first time takes some minutes and downloads about 1 GB (the Android NDK and "
              "Android's 32-bit libraries); later builds take seconds.", flush=True)
        if system.run_bundle() != 0:
            warn("the arm32 runtime could not be built (see above); the app stays as it is")
            return 1
        ok("arm32 runtime built")
    # From the latest release, unless this server has a copy at hand (docs/closed-network.md).
    elif system.tool("runtime", "--refresh").returncode != 0:
        warn("the arm32 runtime could not be had (see above); the app stays as it is. "
             "./opendmtq runtime --build makes it here from this source")
        return 1
    cmd_apk(argparse.Namespace(base=None), show_qr=False)
    return 0


# Jobs of .github/workflows/release.yml that are no tests of the commit themselves.
RELEASE_JOBS = ("qa", "publish")


def commit_gates(sha):
    """What stands against this commit going live, in words: CI on GitHub and the local quality gate (tests/qa.sh)."""
    def ask(path, query):
        r = system.run_program(["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/{path}", "--jq", query], cwd=ROOT)
        return r.stdout.strip() if r and r.returncode == 0 else None

    # Everything CI ran on this commit: finished, and nothing that went wrong.
    runs = ask("check-runs?per_page=100", '.check_runs[] | "\\(.name)=\\(.status)/\\(.conclusion)"')
    if runs is None:
        return ["cannot ask GitHub about this commit: is gh signed in, and is the commit pushed?"]
    problems = []
    if not runs:
        problems.append("CI has not run on this commit")
    for line in runs.splitlines():
        name, _, state = line.partition("=")
        # The release workflow's own steps, when it has run on this commit: its gate may have been tried before tests/qa.sh.
        if name in RELEASE_JOBS:
            continue
        if state not in ("completed/success", "completed/skipped"):
            problems.append(f"CI: {name} is {state}")
    status = ask("status", '[.statuses[] | select(.context == "qa/local")][0].state')
    if status != "success":
        problems.append(f"the local quality gate has not passed on this commit (tests/qa.sh; it is {status or 'not run'})")
    return problems


# How many players are in a song or on air right now, asked of the server's own database by its own data layer (its
# settings from its environment: DATABASE_URL, else the SQLite file the image names), the time a bound number of this
# moment's (the program's clock, as every database takes it).
PLAYING_NOW = "SELECT COUNT(*) FROM LiveSwitch WHERE playing = 1 AND play_at > :since"
# The statement in the server's PHP, as a string of its own (JSON's quoting is PHP's for this text).
PLAYERS_NOW = ('require "/opt/opendmtq/game/src/data/db.php"; '
               '$d = OdqDb::open(OdqDbSettings::current()->forTool(), "opendmtq-cli"); '
               f'echo (int)$d->value({json.dumps(PLAYING_NOW)}, [":since" => time() - 900]);')


def players_now():
    """How many players are in a song or on air right now, by the server's own table; None when it cannot be asked."""
    r = system.compose("exec", "-T", "server", "php", "-r", PLAYERS_NOW, check=False, capture=True)
    return int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None


def cmd_deploy(args):
    """This commit on the live server: only what passed its tests, not over anyone's song, a backup first, and checked after."""
    sha = system.git("rev-parse", "HEAD")
    if not sha:
        die("this copy is no git checkout: use ./opendmtq up")
    if system.git("status", "--porcelain"):
        die("the tree has changes that are not committed: a deploy is of a commit (./opendmtq up runs what is here)")
    if args.no_gates:
        warn("not asking whether this commit passed its tests (--no-gates)")
    else:
        problems = commit_gates(sha)
        if problems:
            for problem in problems:
                warn(problem)
            die("not deploying this commit; --no-gates goes ahead anyway")
        ok("CI and the local quality gate passed on this commit")
    # The images first: it takes minutes, and whoever starts a song meanwhile counts. A failure here stops the deploy, or the
    # old code would go on running under this commit's name.
    system.build("server", "tools", profile="tools", strict=True)
    if system.container_state() == "running":
        playing = players_now()
        if playing and not args.now:
            die(f"{playing} player(s) in a song right now: try again later; --now goes ahead anyway")
        if playing is None:
            warn("could not ask the server whether anyone is playing")
    # With the server stopped as well: nothing about that makes a backup less wanted.
    path = backup.create("deploy")
    if path:
        ok(f"backup {os.path.relpath(path, ROOT)}")
    cmd_up(args)
    failures = checks.end_to_end()
    if failures:
        die(f"the new version failed {failures} check(s) above. The way back: git checkout <the commit before>, ./opendmtq up, "
            "and ./opendmtq restore if the data needs it")
    ok(f"deployed {system.code_version()}")


def cmd_setup(args):
    # The wordmark, its blank line from the first step's heading (step() brings one).
    look.banner(system.code_version(), gap=False)
    if env.windows_drive(ROOT):
        print()
        warn("this repository is on a Windows drive: the database is slow there and file owners cannot be set")
    step("1/5  Address phones will use")
    before = env.load(ENV_FILE).get("PUBLIC_HOST", "")
    host = ensure_env(args.host)

    step("2/5  Game files")
    source, names = args.source, None
    if not source and not (have_game_data() and has_base()):
        # Nothing imported yet and no folder given: look where downloads usually land.
        found = discover.find()
        if not found:
            # Where it looked and the names it takes: a file of another name was there, maybe.
            die(f"{discover.not_found()}. Put one of those words in the file's name, or run: ./opendmtq setup "
                "--from <folder> (docs/troubleshooting.md, \"Setup cannot find the game files\")")
        source, names = found[0]
        if len(found) > 1 and sys.stdin.isatty():
            print("  Game files found in more than one place:")
            for i, (folder, hits) in enumerate(found, 1):
                print(f"    {i}. {folder}  ({count(len(hits), 'file')})")
            pick = input("  Use which? [1] ").strip() or "1"
            if not pick.isdigit() or not 1 <= int(pick) <= len(found):
                die("no folder chosen")
            source, names = found[int(pick) - 1]
        ok(f"using game files in {source}: {', '.join(names)}")
    if source:
        # Found by name: those files only. Given with --from: the whole folder. The songs come in a step of their own.
        songs = args.songs
        if songs is None and song_count() == 0 and sys.stdin.isatty():
            songs = (input("  Import the songs from there too? [Y/n] ").strip().lower() or "y").startswith("y")
        cmd_import(argparse.Namespace(path=source, names=names, songs=bool(songs), no_game_data=False))
    if not have_game_data() or not has_base():
        die("still missing the client data or the base APK after the import (see above)"
            + ("; if they are in another folder, pass it: ./opendmtq setup --from <folder>" if names else ""))
    ok("client data and base APK present")
    songs_in = song_count()
    if songs_in:
        ok(count(songs_in, "song"))
    else:
        warn("no songs yet: the game starts with an empty song list. Add them with "
             "./opendmtq import --songs <folder with your game files>, or one by one on the admin pages")

    step("3/5  Server (also builds the phone app)")
    # A setup tries the installer for Windows again whatever a fetch that failed within the day says: its note (the
    # tools' windows_client.FAILED) is what holds the builder's next fetch off for a day.
    try:
        os.remove(os.path.join(DATA, "apk", "client-windows-error.txt"))
    except OSError:
        pass
    cmd_up(args)
    # As up left it: a server set up on port 80 before 0.11.0 has moved to its new port there.
    host = require_host()

    step("4/5  Phone app")
    if args.rebuild_apk:
        cmd_apk(argparse.Namespace(base=None), show_qr=False)
    elif apk_host() == host:
        ok(f"app for {host} is ready")

    step("5/5  Network access")
    port = env.listen_port(env.load(ENV_FILE))
    internet = not env.is_lan_only(host)
    if env.is_wsl():
        # --no-firewall leaves Windows' firewall alone, its question to PowerShell about the rule too.
        if args.no_firewall:
            warn(f"skipped the firewall; phones cannot connect until TCP {port} is allowed")
        elif system.firewall_rule_present(port, internet):
            ok(f"Windows firewall rule '{system.firewall_rule_name(port)}'")
        else:
            open_firewall(port, internet)
    else:
        ok(f"phones connect on TCP {port} from {'anywhere' if internet else 'the local network'}")

    signin_moved(before)

    step("Self-check")
    failures = checks.end_to_end()

    lan = env.is_lan_only(host)
    where = "same Wi-Fi" if lan else "anywhere"
    # Only a server set up for the internet sends the browser to HTTPS, and only there does the browser ask about the
    # server's own certificate: what it shows then, said where it applies.
    https = "" if lan else (f" The page opens on HTTPS with the server's own certificate, which browsers warn about once (a phone "
                            f"that installs http://{host}/ca.crt does not).")
    # The end comes whatever the self-check found: the server runs and its app is built by now, and the owner needs the
    # sign-in (its password shown only here) and the code to look at what failed and to go on.
    for line in setup_end_lines(host, where, https, env.load(ENV_FILE), checked=not failures):
        print(line)
    system.tool("qr", f"http://{host}/")
    if failures:
        # What failed, last: the command's last line and its status, after everything the owner needs to go on.
        die(f"{count(failures, 'check')} of the self-check failed above")
    return 0


def setup_end_lines(host, where, https, values, checked=True):
    """What the setup ends with, before the QR code: the addresses block, what is done and the phone's steps, each block
    one blank line from the next, every line on the common left edge (look.py). checked: False when the self-check found
    something wrong, which the lines then name instead of saying the setup is done."""
    # The owner's sign-in with its password, as a host install's setup gives it: the first time anyone signs in.
    lines = [""] + address_lines(host, values, password=True) + [""]
    # Done, or (the self-check found something) that the server runs with what it found: not done, not stopped either.
    first = "Done." if checked else "The server runs, with what the self-check found above."
    lines += look.para(f"{first} The site and the app download open to accounts you make: on the admin pages, under "
                       "Accounts, make one for each player.")
    lines += [""] + look.para(f"On the phone ({where}):")
    steps = [f"Open http://{host}/ in the browser, or scan the code below, and sign in.{https}",
             'Tap "Download app (.apk)" and install it (allow installs from the browser when asked). Other servers\' '
             "apps and the original game can stay installed next to it. Later updates install over this one, which keeps "
             "the device's account.",
             "Start the game."]
    lines += [look.item(n, text) for n, text in enumerate(steps, 1)]
    return lines + [""]


# ----------------------------------------------------------------------------- the database, the cache, the settings
# cli/opendmtq_cli/db.py's commands, as the admin pages' Settings card has them. Each step runs in the tools container
# (system.db_step), whose Python has the data layer and the drivers; .env, the server's stop and start and the words stay
# here.

# The server's state folder and SQLite file as the tools container sees them (compose.yaml, service "tools": data/ is
# /data there), and as the server's own container does (data/state is /data there).
TOOLS_STATE = "/data/state"
SERVER_STATE = "/data"


def compose_service(name):
    """The lines of one service in compose.yaml (two spaces in, up to the next service), '' when there is none."""
    try:
        with open(os.path.join(ROOT, "compose.yaml"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    if f"  {name}:" not in lines:
        return ""
    start = lines.index(f"  {name}:")

    def sibling(line):
        # The next service (two spaces in, then a name) or the next top-level key ends this one; comments and blank
        # lines do not.
        if not line.strip() or line.lstrip().startswith("#"):
            return False
        indent = len(line) - len(line.lstrip(" "))
        return indent <= 2

    end = next((i for i in range(start + 1, len(lines)) if sibling(lines[i])), len(lines))
    return "\n".join(lines[start:end])


class ComposePlace(db.Place):
    """This copy's Docker Compose server: .env and data/ here, the server's containers, the steps in the tools
    container (which sees data/ as /data)."""

    cli = "./opendmtq"
    kind = "compose"
    start_words = "./opendmtq up does that"

    def values(self):
        return env.load(ENV_FILE)

    def save(self, updates, drop=()):
        # Out first what goes (but what is written anew), then the new lines.
        gone = [k for k in drop if k not in updates]
        if gone:
            env.drop(ENV_FILE, gone)
        if updates:
            env.save(ENV_FILE, updates)

    def environ(self):
        values = self.values()
        # The database's and the cache's settings: the process's own over .env's, as compose passes them on.
        out = {k: os.environ.get(k) or values.get(k) for k in db.DATABASE_KEYS + db.CACHE_KEYS
               if os.environ.get(k) or values.get(k)}
        out = self.for_steps(out)
        # The server's own SQLite file and folder, as the tools container sees them (TOOLS_PATHS too).
        out.update({"OPENDMTQ_DB": f"{TOOLS_STATE}/dmtq.db3", "OPENDMTQ_STATE": TOOLS_STATE})
        return out

    def for_steps(self, environ):
        out = dict(environ)
        # A password's file is this PC's: the tools container sees none of it, so the step gets its first line instead.
        for name, value in db.PASSWORD_FILES.items():
            if out.get(name):
                # A path as compose reads it for the containers' secret: from this copy's folder when it is relative.
                password = db.read_first_line(os.path.join(ROOT, out.pop(name)))
                if password is None:
                    die(f"cannot read the password's file {environ[name]} ({name} in .env)")
                out[value] = password
        for name in ("DATABASE_URL", "CACHE_URL"):
            if out.get(name):
                out[name] = self.url_for_steps(out[name])
        return out

    def url_for_steps(self, url):
        # A certificate or key under data/ (data/secrets, say) is under /data in the tools container.
        return url.replace(DATA.rstrip("/") + "/", "/data/")

    def on_this_pc(self, path):
        return os.path.join(DATA, path[len("/data/"):]) if path.startswith("/data/") else path

    def default_sqlite(self):
        return f"{TOOLS_STATE}/dmtq.db3"

    def secrets(self):
        return os.path.join(DATA, "secrets")

    def secrets_ready(self):
        # Every folder the containers mount: data/secrets 0700 and, run as root, the containers' user's (whose file a
        # password kept there then is too).
        system.make_data_dirs()
        return super().secrets_ready()

    def files_problem(self, key, url, password_file=None):
        # The server's, the admin pages' and the builder's containers see data/secrets at its own path on this PC
        # (OPENDMTQ_SECRETS) and no other folder of this PC's: a certificate or key elsewhere they would not find.
        secrets = os.path.realpath(self.secrets()) + os.sep
        for option, path in db.url_files(url):
            if not (os.path.isabs(path) and os.path.realpath(path).startswith(secrets)):
                return (f"On Docker Compose the server's containers read the files {key} names from data/secrets: {option}="
                        f"{path} is not there (put it in {self.secrets()} and name it by its path there)")
        # A password's file is handed to them as a secret, as it is: run as root, they run as www-data (system.run_ids),
        # which must be able to read it.
        if password_file and os.getuid() == 0:
            uid, gid = system.run_ids()
            try:
                st = os.stat(password_file)
            except OSError:
                # Not there: said where it is read.
                return None
            readable = (st.st_mode & 0o004 or (st.st_uid == uid and st.st_mode & 0o400)
                        or (st.st_gid == gid and st.st_mode & 0o040))
            if not readable:
                return (f"the server's containers run as uid {uid} and cannot read {password_file}: sudo chown {uid}:{gid} "
                        f"{password_file} gives it to them")
        return None

    def work(self):
        return "/data/backups"

    def unheard(self, key):
        # compose.yaml says what the server's containers get from .env: a setting it does not hand on would leave .env
        # saying one database and the containers using another.
        for service in ("server", "admin"):
            if f"{key}:" not in compose_service(service):
                return f"this copy's compose.yaml hands no {key} to its {service} service: update OpenDMTQ first"
        return None

    def running(self):
        return system.container_state() == "running"

    def stop(self):
        # The parts that write the database; the edge answers meanwhile that the server is away.
        system.compose("stop", "server", "admin")

    def start(self):
        system.compose("up", "-d", "server", "admin", "edge")
        if not wait_healthy():
            not_healthy()

    def restart(self):
        if self.running():
            self.say("Starting the server again with it")
            restart_server()

    def before_start(self):
        if backup.network_database():
            return {}
        r = system.tool("repair", "before-start", container_env=tools_env(), capture=True)
        try:
            return dict(json.loads(r.stdout.strip().splitlines()[-1]))
        except (IndexError, TypeError, ValueError):
            # The tools could not say: their last words, and the start goes on.
            return {"why": ((r.stderr or "").strip().splitlines() or ["the tools ended with no word"])[-1]}

    def migrate(self, environ, args):
        """setup-db.php in the server's own image (its PHP and its drivers), on the database environ names; data/state
        is /data there."""
        system.build("server")
        e = dict(environ)
        # The tools container's paths as the server's container has them.
        for name in ("OPENDMTQ_DB", "OPENDMTQ_STATE"):
            if e.get(name, "").startswith(TOOLS_STATE):
                e[name] = SERVER_STATE + e[name][len(TOOLS_STATE):]
        e.setdefault("OPENDMTQ_STATE", SERVER_STATE)
        e.pop("OPENDMTQ_ROOT", None)
        # The server's service hands its container the database .env names now (compose.yaml): each of the database's
        # settings environ leaves out (or empty) goes in empty, written out, which the data layer takes as not set, so
        # that the runner prepares the database environ names alone (a move back to SQLite's file would else prepare the
        # one it leaves).
        blank = [key for key in db.DATABASE_KEYS if not e.get(key)]
        for key in blank:
            e.pop(key, None)
        passed = []
        for key in e:
            passed += ["-e", key]
        for key in blank:
            passed += ["-e", f"{key}="]
        r = system.compose("run", "--rm", "--no-deps", *passed, "--entrypoint", "php", "server",
                           "/opt/opendmtq/game/bin/setup-db.php", *args, extra_env=e, check=False, capture=True)
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    def fetch(self, path, token=None):
        values, port = self.values(), env.listen_port(self.values())
        ask = lambda port: checks.http(f"http://{checks.local_address(values)}:{port}{path}", headers={"Authorization": f"Bearer {token}"} if token else None)
        status, body = ask(port)
        if not status:
            # The port it is still on, while a move waits for its next start.
            for before in sorted(system.edge_ports() - {port})[:1]:
                status, body = ask(before)
        return status, body.decode("utf-8", "replace")

    def ok(self, msg):
        ok(msg)

    def warn(self, msg):
        warn(msg)

    def say(self, msg=""):
        print(msg)

    def rows(self, pairs):
        for line in look.rows(pairs):
            print(line)

    def die(self, msg):
        die(msg)


# Where the HTTPS check sees the edge's folder of this copy (server/edge, read-only) and the files it checks, in the
# server's image (its PHP has openssl: the one check, server/edge/check.php, that the edge's files are held to).
EDGE_IN_SERVER = "/opt/opendmtq-edge"
CHECKED_IN_SERVER = "/opt/opendmtq-check"


class ComposeHttps(https.Place):
    """This copy's HTTPS: the edge's files in data/https, the check in the server's image, the
    edge started again by compose."""

    cli = "./opendmtq"

    def data(self):
        return DATA

    def address(self):
        return env.load(ENV_FILE).get("PUBLIC_HOST", "")

    def prepare(self):
        # The check runs in the server's image: built when it is not here yet (a copy before its first up).
        system.build("server")

    def check(self, folder, host, mark=False):
        # The folder mounted as it is (the mark is written into it), the edge's folder of this copy read-only beside it.
        args = ["run", "--rm", "--no-deps", "-v", f"{os.path.join(ROOT, 'server', 'edge')}:{EDGE_IN_SERVER}:ro",
                "-v", f"{folder}:{CHECKED_IN_SERVER}", "--entrypoint", "php", "server", f"{EDGE_IN_SERVER}/check.php",
                "--cert", f"{CHECKED_IN_SERVER}/server.crt", "--key", f"{CHECKED_IN_SERVER}/server.key", "--host", host]
        # The owner's own authority, where there is one; without it the chain must end at one the system trusts.
        if os.path.isfile(os.path.join(folder, "ca.crt")):
            args += ["--ca", f"{CHECKED_IN_SERVER}/ca.crt"]
        if mark:
            args += ["--mark", CHECKED_IN_SERVER]
        r = system.compose(*args, check=False, capture=True)
        return https.answer_of((r.stdout or "") + "\n" + (r.stderr or ""), r.returncode, CHECKED_IN_SERVER, folder)

    def running(self):
        return system.container_state("edge") == "running"

    def restart_edge(self):
        # Its start picks the certificate (server/edge/start.sh); the server and the admin pages go on as they are.
        system.compose("up", "-d", "--no-deps", "--force-recreate", "edge")
        if not wait_healthy():
            not_healthy()

    def edge_said(self):
        r = system.compose("logs", "--no-log-prefix", "--tail", "40", "edge", check=False, capture=True)
        return https.edge_words((r.stdout or "") + "\n" + (r.stderr or ""))

    def ensure_own(self):
        ensure_https(self.address())

    def hand_over(self, path):
        # Run as root, the containers run as www-data (system.run_ids): the files are theirs, as data/'s are.
        if os.getuid() == 0:
            uid, gid = system.run_ids()
            os.chown(path, uid, gid)

    def ok(self, msg):
        ok(msg)

    def warn(self, msg):
        warn(msg)

    def say(self, msg=""):
        print(msg)

    def rows(self, pairs):
        for line in look.rows(pairs):
            print(line)

    def die(self, msg):
        die(msg)


def https_commands():
    """The HTTPS commands on this copy."""
    return https.Https(ComposeHttps())


def run_https(name, args):
    """One of the HTTPS commands (https.add_commands' names), for this copy."""
    return https.dispatch(https_commands(), name, args)


def run_game(name, args):
    """One of the game's commands (game.add_commands' names), for this copy."""
    return game.dispatch(game.Game(ComposePlace(), db.Container(system.db_step)), name, args)


def signin_commands():
    """The sign-in services' commands on this copy."""
    # The edge's own files say whether it answers HTTPS, while the server does not run to say it.
    on = lambda: https.state_of(DATA)["state"] in ("own", "owner")
    return signin.SignIn(ComposePlace(), db.Container(system.db_step), on)


def run_signin(name, args):
    """One of the sign-in services' commands (signin.add_commands' names), for this copy."""
    return signin.dispatch(signin_commands(), name, args)


def signin_moved(before):
    """After the server's address changed from before: what its sign-in services need (signin.SignIn.moved). A server with no
    address or no database before has none."""
    now = env.load(ENV_FILE).get("PUBLIC_HOST", "")
    if not env.check_host(before) and now != before and (backup.network_database() or os.path.isfile(backup.DB)):
        signin_commands().moved(now)


def run_db(name, args):
    """One of the database's, the cache's or the settings' commands (db.add_commands' names), for this copy; cache use
    valkey is the bundled one's (cmd_cache_use_bundled), and cache off stops the bundled one the server used."""
    if name == "cache-use" and getattr(args, "url", "") == "valkey":
        return cmd_cache_use_bundled(args)
    was = env.load(ENV_FILE).get("CACHE_URL", "")
    status = db.dispatch(db.Commands(ComposePlace(), db.Container(system.db_step)), name, args)
    if name == "cache-off" and was == BUNDLED["valkey"]:
        bundled_down("valkey")
    return status


# The database and cache servers compose.yaml offers on this PC, each under a profile of its own, for an owner who wants
# one beside the server: the service, and where the server's containers reach it on the stack's network.
# Their password is one made here, in data/secrets (each service reads it from there).
BUNDLED = {"mariadb": "mariadb://opendmtq@mariadb:3306/opendmtq", "postgres": "postgres://opendmtq@postgres:5432/opendmtq",
           "valkey": "redis://opendmtq@valkey:6379/0"}
BUNDLED_SECRETS = {"mariadb": "db-password", "postgres": "db-password", "valkey": "cache-password"}


def bundled_password(service):
    """The bundled service's password: data/secrets/<its file>, made once (random, its owner only) and kept, which the
    service and the server's containers both read: the folder and the file the containers' user's (www-data's when this
    runs as root), as the rest of data/ is."""
    import secrets
    # Every folder the containers mount, data/secrets (0700) and the bundled databases' among them, before any container
    # starts: Docker would make a missing one as root.
    system.make_data_dirs()
    folder = os.path.join(DATA, "secrets")
    os.makedirs(folder, exist_ok=True)
    os.chmod(folder, 0o700)
    path = os.path.join(folder, BUNDLED_SECRETS[service])
    if not os.path.isfile(path):
        # Its owner the folder's (write_private), which the containers' user owns.
        env.write_private(path, secrets.token_urlsafe(24) + "\n")
    return path


def bundled_up(service):
    """The bundled service on: its profile among COMPOSE_PROFILES in .env (so that every compose command sees it), the
    container started, and waited for until it answers as the server would reach it (two minutes at most)."""
    if not compose_service(service):
        die(f"this copy's compose.yaml has no {service} service: update OpenDMTQ first; nothing changed")
    password = bundled_password(service)
    # Its files' folder the containers' user's to write (one Docker made as root, before 0.12.0's command line made it,
    # would stop the service at its start, with nothing said here for two minutes).
    files = os.path.join(DATA, service)
    if service in ("mariadb", "postgres") and os.path.isdir(files) and not os.access(files, os.W_OK):
        uid, gid = system.run_ids()
        die(f"data/{service} belongs to another user, and the {service} service runs as uid {uid}: take it back once "
            f"with sudo chown -R {uid}:{gid} {files}")
    profiles = [p for p in env.load(ENV_FILE).get("COMPOSE_PROFILES", "").split(",") if p]
    if service not in profiles:
        env.save(ENV_FILE, {"COMPOSE_PROFILES": ",".join(profiles + [service])})
    system.compose("--profile", service, "up", "-d", service)
    step = "cache-test" if service == "valkey" else "test"
    key = "CACHE" if service == "valkey" else "DATABASE"
    first = db.read_first_line(password)
    for _ in range(120):
        answer = db.Container(system.db_step).run(step, {f"{key}_URL": BUNDLED[service], f"{key}_PASSWORD": first})
        # It answers; or it answers and this server runs on it already (its worker's lease there), which the move
        # after says in words, rather than two minutes of waiting for an answer it had.
        if answer.get("ok") or answer.get("why") == "in_use":
            return password
        time.sleep(1)
    die(f"the {service} service did not answer within two minutes: "
        + (answer.get("detail") or answer.get("why") or "") + f"; ./opendmtq logs {service} says more")


def bundled_down(service):
    """The bundled service off, once the server no longer uses it: its profile out of COMPOSE_PROFILES, its container
    stopped (its data stays in data/)."""
    profiles = [p for p in env.load(ENV_FILE).get("COMPOSE_PROFILES", "").split(",") if p and p != service]
    if profiles:
        env.save(ENV_FILE, {"COMPOSE_PROFILES": ",".join(profiles)})
    else:
        env.drop(ENV_FILE, ("COMPOSE_PROFILES",))
    if compose_service(service):
        system.compose("--profile", service, "stop", service, check=False)


def cmd_db_use(args):
    """./opendmtq db use mariadb|postgres|sqlite: the server's data moved to a database that runs on this PC in a
    container of its own (its password made here), or back to the SQLite file; the bundled one stopped when nothing uses
    it."""
    import argparse as argparse_module
    was = env.load(ENV_FILE).get("DATABASE_URL", "")
    if args.what == "sqlite":
        status = run_db("db-move", argparse_module.Namespace(url="sqlite:", password_file=None, replace=args.replace))
    else:
        password = bundled_up(args.what)
        status = run_db("db-move", argparse_module.Namespace(url=BUNDLED[args.what], password_file=password,
                                                             replace=args.replace))
    # The bundled database the data left: stopped, its files kept (the move says the old data stays as it was).
    for service in ("mariadb", "postgres"):
        if was == BUNDLED[service] and env.load(ENV_FILE).get("DATABASE_URL", "") != was:
            bundled_down(service)
    return status


def cmd_cache_use_bundled(args):
    """./opendmtq cache use valkey: the bundled Valkey started (its password made here) and the server on it."""
    import argparse as argparse_module
    password = bundled_up("valkey")
    return run_db("cache-use", argparse_module.Namespace(url=BUNDLED["valkey"], password_file=password))


def database_problem():
    """Why the network database .env names cannot be used, in the Database group's words, or None (on SQLite always:
    the server's start makes or upgrades its file). up asks it before it starts the rest."""
    place = ComposePlace()
    if not place.values().get("DATABASE_URL") and not os.environ.get("DATABASE_URL"):
        return None
    look_at = db.Container(system.db_step).run("look", place.environ())
    if look_at.get("dialect") == "sqlite" or look_at.get("state") in ("ok", "preparing", "none"):
        return None
    if look_at.get("state") == "newer":
        return f"it was prepared by a newer OpenDMTQ (version {look_at.get('schema')}): start that release or a newer one"
    if look_at.get("state") == "read_only":
        return "it takes no writes (a replica)"
    return (f"{db.where_shown(look_at) or 'DATABASE_URL'}: "
            f"{db.why_words(look_at.get('why'), look_at.get('detail', ''), db.where_of(look_at))}")


# ----------------------------------------------------------------------------- entry point

def parser():
    """Every command with what it takes."""
    # The epilog as written, its lines kept: deploy, a maintainer's command for a live server, under a heading of its own
    # there rather than in the list a newcomer reads.
    ap = argparse.ArgumentParser(prog="opendmtq", description="Run a DJMAX Technika Q server for phones on your network.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="New here? Run ./opendmtq setup. It finds the game files and does the rest.\n\n"
                                        "for a live server's maintainers (docs/testing.md, \"A deploy\"):\n"
                                        "  deploy    put this commit on the live server: only if its tests passed, not\n"
                                        "            during a song, with a backup first")
    sub = ap.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("setup", help="first run, or re-run any time: address, files, server, APK, firewall, check")
    p.add_argument("--from", dest="source", metavar="FOLDER", help="folder (or file) with the downloaded game files")
    p.add_argument("--host", help="LAN address to use instead of the detected one (host:port for another port)")
    p.add_argument("--rebuild-apk", action="store_true", help="rebuild the APK even if it is current")
    p.add_argument("--no-firewall", action="store_true", help="do not touch the Windows firewall")
    songs = p.add_mutually_exclusive_group()
    songs.add_argument("--songs", dest="songs", action="store_true", default=None, help="import the songs found with the game files, without asking")
    songs.add_argument("--no-songs", dest="songs", action="store_false", help="leave the songs out (the game starts with an empty song list)")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("import", help="take the base APK and the client data (and with --songs the song data) from a folder of your game files")
    p.add_argument("path")
    p.add_argument("--songs", action="store_true", help="import the songs too (on their own with --no-game-data)")
    p.add_argument("--no-game-data", action="store_true", help="leave the client data as it is")
    p.add_argument("--check", action="store_true", help="only say what each file there is and whether it can be used")
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("up", help="start (or update) the server")
    p.add_argument("--no-firewall", action="store_true", help="do not touch the Windows firewall")
    p.set_defaults(fn=cmd_up)
    # No help here: under the epilog's heading, out of the list (argparse lists the commands that have one).
    p = sub.add_parser("deploy", description="Put this commit on the live server: only if its tests passed, not during a song, "
                                             "with a backup first.")
    p.add_argument("--now", action="store_true", help="go ahead although someone is in a song")
    p.add_argument("--no-gates", action="store_true", help="go ahead without asking whether this commit passed its tests")
    p.set_defaults(fn=cmd_deploy)
    sub.add_parser("down", help="stop the server, then back it up").set_defaults(fn=cmd_down)
    sub.add_parser("restart", help="down, then up").set_defaults(fn=cmd_restart)
    sub.add_parser("status", help="one-screen summary").set_defaults(fn=cmd_status)

    p = sub.add_parser("logs", help="server request log (or the app builder's: logs builder)")
    # The database's and the cache's services of this PC's own too, which the words of a service that did not start name.
    p.add_argument("service", nargs="?", default="server",
                   choices=["server", "builder", "admin", "edge", "mariadb", "postgres", "valkey"])
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("-n", "--tail", type=int, default=100)
    p.set_defaults(fn=cmd_logs)

    p = sub.add_parser("runtime", help="get the newest arm32 runtime for newer phones and broadcasts, then build the app")
    p.add_argument("--build", action="store_true", help="make it here from this source instead (about 1 GB of downloads the first time)")
    p.set_defaults(fn=cmd_runtime)

    p = sub.add_parser("apk", help="rebuild the phone app now (the server also builds it on start)")
    p.add_argument("--base", help="base APK file name in data/apk/base; kept as BASE_APK in .env for later builds")
    p.set_defaults(fn=cmd_apk)

    sub.add_parser("qr", help="show a QR code of the portal address").set_defaults(fn=cmd_qr)

    p = sub.add_parser("name", help="show or change the server's name in the app's title (rebuilds the APK)")
    p.add_argument("name", nargs="?", help='what goes in "TECHNIKA Q (name)"; empty: the address')
    p.set_defaults(fn=cmd_name, base=None)
    p = sub.add_parser("password", help="change the owner's password for the admin pages and the players' site (typed, or one made)")
    p.set_defaults(fn=cmd_password)
    p = sub.add_parser("port", help="show the server's one port, or move it to another (from the next start, with a new app)")
    p.add_argument("port", nargs="?", type=int, help="the new port, 1 to 65535; one another program holds is refused")
    p.set_defaults(fn=cmd_port)
    p = sub.add_parser("host", help="show or change the LAN address (rebuilds the APK)")
    p.add_argument("address", nargs="?")
    p.set_defaults(fn=cmd_host, base=None)

    p = sub.add_parser("check", help="walk the game's whole path against the running server")
    p.add_argument("--url", help="check this server instead of the local one, e.g. http://127.0.0.1:18080")
    p.set_defaults(fn=cmd_check)
    sub.add_parser("doctor", help="find what is missing or wrong, with the fix for each").set_defaults(fn=cmd_doctor)
    sub.add_parser("backup", help="back up database, signing key and settings").set_defaults(fn=cmd_backup)
    sub.add_parser("backups", help="list backups").set_defaults(fn=cmd_backups)

    p = sub.add_parser("restore", help="restore a backup (the current state is backed up first)")
    p.add_argument("name", help="a name from ./opendmtq backups, or the path of an archive copied here")
    p.add_argument("--with-key", action="store_true",
                   help="also replace the signing key (moving to a new machine: phones keep their app)")
    p.add_argument("--key-only", action="store_true",
                   help="put back the signing key alone: the database and the rest stay as they are")
    p.set_defaults(fn=cmd_restore)

    p = sub.add_parser("expose", help="reach the server from the internet under a host name (DDNS or domain)")
    p.add_argument("name", nargs="?", help="host name that points at your public IP, e.g. myhome.example.com")
    p.add_argument("--port", type=int, help="TCP port to forward on the router (default: the port the server has)")
    p.add_argument("--off", action="store_true", help="go back to local-network only, on the port the server had there")
    p.add_argument("--host", help="with --off: the LAN address to use instead of the detected one (host:port for another port)")
    p.add_argument("--no-firewall", action="store_true", help="do not touch the Windows firewall")
    p.add_argument("--admin-public", action="store_true",
                   help="also serve the admin pages on the public port (over HTTPS with the server's own certificate)")
    p.set_defaults(fn=cmd_expose)

    sub.add_parser("repair", help="check and repair: folders, images, certificates, database, song list, app").set_defaults(
        fn=cmd_repair)
    p = sub.add_parser("delete-data", help="list the server's data by part, or delete parts of it (a backup first)")
    p.add_argument("parts", nargs="*", metavar="part", help="database, recordings, songs, apps, backups, logs or game")
    p.add_argument("--no-backup", action="store_true", help="no backup first")
    p.add_argument("--yes", action="store_true", help="do not ask")
    p.set_defaults(fn=cmd_delete_data)
    p = sub.add_parser("uninstall", help="remove this server: containers, images, its folder")
    p.add_argument("--keep-data", action="store_true", help="leave data/ and .env in the folder")
    p.add_argument("--yes", action="store_true", help="do not ask")
    p.set_defaults(fn=cmd_uninstall)
    p = sub.add_parser("firewall", help="allow phones through the Windows firewall (WSL; asks for admin once)")
    p.add_argument("--remove", action="store_true")
    p.set_defaults(fn=cmd_firewall)
    # The database, the cache and the settings, as the admin pages' Settings card has them (a host install's program has
    # the same ones, in the same words).
    groups = db.add_commands(sub, run_db)
    # Docker Compose's own: a database or a cache that runs on this PC in a container beside the server.
    p = groups["db"].add_parser("use", help="keep the data in a database on this PC in its own container (mariadb or "
                                            "postgres), or back in SQLite's file (sqlite)")
    p.add_argument("what", choices=["mariadb", "postgres", "sqlite"])
    p.add_argument("--replace", action="store_true", help="replace another OpenDMTQ server's data there")
    p.set_defaults(fn=cmd_db_use)
    # The server's HTTPS certificate, as the admin pages' HTTPS group has it.
    https.add_commands(sub, run_https)
    # The sign-in services, as the admin pages' Sign-in page has them.
    signin.add_commands(sub, run_signin)
    # What is locked in the game, its quests and its mails, likewise.
    game.add_commands(sub, run_game)
    return ap


def main(argv=None):
    # Our lines and docker's output interleave in the right order even when piped.
    sys.stdout.reconfigure(line_buffering=True)
    # Help and usage at the usual width on a terminal that says it has none (look.settle_columns).
    look.settle_columns()
    ap = parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 0
    try:
        require(args)
        return args.fn(args) or 0
    except PermissionError as e:
        # Files in data/ of another user (an earlier run with sudo): the way out, not a traceback.
        die(f"no permission: {e}. If an earlier run used sudo, take data/ back once: sudo chown -R "
            f"{os.getuid()}:{os.getgid()} {DATA}")
    except (OSError, sqlite3.Error) as e:
        # A disk that filled up, wherever the command was: said, not shown as a traceback.
        if not ended.disk_full(e, DATA):
            raise
        die(ended.DISK_FULL)
    finally:
        # A database or cache service of this PC's own that the command started for a step (a backup or a look after
        # down) stopped again, unless the server runs on it now.
        system.backing_left()
