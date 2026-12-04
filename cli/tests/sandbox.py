"""A throwaway install for command tests.

The repository root is a temporary folder, and everything that reaches outside the process is a
recorder: docker compose and the tools container, other programs, PowerShell, HTTP, the terminal.
A command that tries to run any other program fails the test instead of touching this machine.
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
from unittest import mock

from opendmtq_cli import app, backup, checks, db, env, keep_tokens, ports, system

# The real repository, for files a command reads from it (the firewall script).
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The data layer, which the restore's keep rules run on (the tools image has it; here the repository's).
if os.path.join(REPO, "tools") not in sys.path:
    sys.path.append(os.path.join(REPO, "tools"))


def done(code=0, stdout="", stderr=""):
    """A finished program's result."""
    return subprocess.CompletedProcess([], code, stdout, stderr)


# The whole of `./opendmtq down`'s last step: every service there is, whatever .env asks for now.
DOWN = ("--profile", "tools", "--profile", "mariadb", "--profile", "postgres", "--profile", "valkey", "down")

_game = []


def game_database():
    """A small, whole game database as one file's bytes: what a server's dmtq.db3 and a backup's hold."""
    if not _game:
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(os.path.join(tmp, "dmtq.db3"))
            con.execute("CREATE TABLE Member (id INTEGER, nickname TEXT, guid TEXT, udid TEXT)")
            con.execute("CREATE TABLE Play (pattern_id INTEGER, user_id INTEGER, score INTEGER)")
            con.commit()
            con.close()
            with open(os.path.join(tmp, "dmtq.db3"), "rb") as f:
                _game.append(f.read())
    return _game[0]


def killed_server(path, rows=5):
    """The SQLite database of a server that was ended, not asked to close it, at path: a program of its own plays rows scores and
    goes without a word, and all of them are in the log beside the file (dmtq.db3-wal)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.Popen([sys.executable, "-I", "-c", "import os, sqlite3, sys\n"
                      "con = sqlite3.connect(sys.argv[1])\n"
                      "con.execute('PRAGMA journal_mode = WAL')\n"
                      "con.execute('CREATE TABLE Play (score)')\n"
                      "con.executemany('INSERT INTO Play VALUES (?)', [(n,) for n in range(int(sys.argv[2]))])\n"
                      "con.commit()\n"
                      "os._exit(9)", path, str(rows)]).wait()


def check_answer(files):
    """server/edge/check.php's answer on files (cert, key, ca), standing in for it from the files themselves: none
    without a certificate or a key, else the certificate as it describes one ("DNS:" and "IP Address:" names, Unix
    times), the authority the owner's with a ca.crt and public without. What it holds the key and the chain to is the
    real check's (tests/https/compose.sh runs it)."""
    import ipaddress
    cert = db.certificate(files["cert"])
    if "problem" in cert:
        return {"ok": False, "why": "not_certificate", "detail": f"{files['cert']} holds no PEM certificate"}
    with open(files["key"], "rb") as f:
        key = f.read()
    if b"PRIVATE KEY" not in key:
        return {"ok": False, "why": "no_key", "detail": f"{files['key']} holds no PEM key it can open"}

    def named(name):
        try:
            ipaddress.ip_address(name)
            return f"IP Address:{name}"
        except ValueError:
            return f"DNS:{name}"

    with open(files["cert"], encoding="ascii", errors="replace") as f:
        chain = f.read().count("-----BEGIN CERTIFICATE-----")
    return {"ok": True, "subject": cert["subject"], "issuer": cert["issuer"], "names": [named(n) for n in cert["names"]],
            "fingerprint": cert["fingerprint"], "begins": int(cert["ends_at"]) - 30 * 86400, "ends": int(cert["ends_at"]),
            "authority": "owner" if "ca" in files else "public", "chain": chain}


class Sandbox:
    def __init__(self, env_text="PUBLIC_HOST=192.168.0.10\n", detected="192.168.0.10", wsl=False):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.data = os.path.join(self.root, "data")
        self.env_file = os.path.join(self.root, ".env")
        if env_text is not None:
            self.write(".env", env_text)
        os.makedirs(os.path.join(self.root, "cli"))
        shutil.copyfile(os.path.join(REPO, "cli", "firewall.ps1"), os.path.join(self.root, "cli", "firewall.ps1"))
        self.detected = detected
        self.wsl = wsl
        # Ports something else on the machine answers on, and the one this server's own edge publishes.
        self.busy_ports = set()
        self.edge_port = None
        # The port this server's own admin pages publish, as a server set up before 0.11.0 had them (None: none).
        self.admin_port = None
        # Docker Engine unless a test says Docker Desktop or rootless Docker (each decides whether the server PC's visits
        # can be told apart).
        self.docker_desktop = False
        self.rootless = False
        # What `docker inspect` says about the server container, and whether its portal answers.
        self.state = None
        self.healthy = True
        # What the HTTPS probe reports (None: the door answers with a fitting certificate).
        self.https = None
        # The edge container's state (the public port).
        self.edge = "running"
        # What `docker inspect` says of the database's and the cache's services of this PC's own (COMPOSE_PROFILES):
        # healthy, as while the stack runs; None once down has taken them away. compose up --wait makes them healthy.
        self.backing = "healthy"
        # What the server-side builder reports: True when it built a new app.
        self.built = False
        self.compose_calls, self.tool_calls, self.urls, self.scripts = [], [], [], []
        self.tool_services = []
        # How many API tokens the last restore's job kept (keep_tokens.keep), None before one ran; how many accounts
        # (keep_tokens.keep_accounts), None too when the backup's stayed.
        self.tokens_kept = None
        self.accounts_kept = None
        # How many webhooks of the Notices page it kept (keep_tokens.keep_webhooks), None before one ran.
        self.webhooks_kept = None
        # The restored copies the migrations' runner prepared (setup-db.php --snapshot), and its result when a test says
        # it fails: (exit status, output, error).
        self.prepared = []
        self.prepare_fails = None
        # The database's steps the tools container was asked for ({"step", "args"} each), and stand-ins by a step's name
        # for those that need a network database (a function of the step's arguments, giving its answer).
        self.db_steps = []
        self.steps = {}
        # Tool module -> function(args, extra_env) run in its place, returning its exit code, or its whole result (done())
        # where what it prints matters.
        self.tools = {}
        # The server's HTTPS check (server/edge/check.php in the server's image) as it was asked ({"args", "files",
        # "mark"} each), and a test's answer for it (a function of the files by the check's names and the host; None:
        # check_answer's, from the files themselves). The edge's starts, whether nginx refuses the owner's pair, and
        # what its log says.
        self.edge_checks = []
        self.edge_check = None
        self.edge_starts = 0
        self.edge_refuses_owner = False
        self.edge_log = ""
        # Program name prefix -> result, for the programs a command may run.
        self.programs = {("docker", "info"): done(0, "29.0.0\n"), ("docker", "exec"): done(0),
                         # No image of a version before, and no container that was made from one.
                         ("docker", "ps", "-aq"): done(0), ("docker", "image", "ls"): done(0),
                         # No container that publishes a port asked about.
                         ("docker", "ps", "--filter"): done(0),
                         # A Docker Compose new enough for compose.yaml (system.COMPOSE_OLDEST), unless a test says another.
                         ("docker", "compose", "version"): done(0, "2.29.7\n"),
                         # WSL in NAT mode, as the tests that pass wsl=True picture it.
                         ("wslinfo", "--networking-mode"): done(0, "nat\n")}
        # Windows side: False while PowerShell cannot be reached (see windows_reachable).
        self.windows = False
        self.out, self.err = io.StringIO(), io.StringIO()

    # ------------------------------------------------------------------ files

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, content):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb" if isinstance(content, bytes) else "w") as f:
            f.write(content)
        return path

    def read(self, rel):
        with open(self.path(rel), "rb") as f:
            return f.read()

    def env(self):
        return env.load(self.env_file)

    def archive(self, rel, members):
        """A backup archive at rel holding {name: bytes}; returns its file name."""
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            for name, data in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return os.path.basename(path)

    def backups(self):
        folder = os.path.join(self.data, "backups")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def output(self):
        return self.out.getvalue() + self.err.getvalue()

    def windows_reachable(self):
        """PowerShell answers."""
        self.windows = True

    def call(self, fn, **args):
        """Run a command function; returns its exit status (a SystemExit's included)."""
        try:
            return fn(argparse.Namespace(**args)) or 0
        except SystemExit as e:
            return e.code

    # ------------------------------------------------------------------ recorders

    def _compose(self, *args, extra_env=None, check=True, capture=False, send=None):
        self.compose_calls.append(args)
        words = " ".join(args)
        if "cp /in/dmtq.db3 " in words or "rm -f /data/state/.restoring.db3" in words:
            # The restore's jobs in the tools container: each shell line, step by step, on this sandbox's folders.
            return done(0, self._restore_job(args[-1], (extra_env or {}).get("IMPORT_FROM", "")))
        elif args[-3:-2] == ("/in/keep_tokens.py",):
            return done(0, self._keep_and_swap(*(os.path.join(self.data, path[len("/data/"):]) for path in args[-2:])))
        elif "--snapshot" in args:
            # The migrations' runner on the restored copy, in the server's image (data/state is /data there).
            return self._prepare_snapshot(args[args.index("--snapshot") + 1])
        elif "python3" in args and "-c" in args and send:
            # One step of the database's commands in the tools container (system.db_step).
            return self._db_step(json.loads(send))
        elif any(a.endswith("/check.php") for a in args):
            # The owner's certificate checked in the server's image (https.py's place).
            return self._check_php(args)
        elif args[0] == "logs" and "edge" in args:
            return done(0, self.edge_log)
        if args[0] == "up" and "edge" in args and ("--force-recreate" in args or self.edge != "running"):
            # The edge (re)made: its start picks the certificate it answers with. Its state stays the test's (one that
            # stops at once, say).
            self._edge_start()
        if "--wait" in args:
            # A database's or the cache's service of this PC's own, started and waited for (system.backing_up).
            self.backing = "healthy"
        elif "stop" in args and args[0] == "--profile":
            self.backing = "exited"
        if "down" in args:
            self.state = None
            self.backing = None
        elif args[0] == "stop":
            self.state = "exited"
        elif args[0] == "start" or (args[0] == "up" and "server" in args):
            self.state = "running"
        return done()

    # What a database file starts with: the restore's jobs leave the tests' archives that hold a few bytes for one alone
    # (the restore's own check of the archive, database_problem, stands before them in a real run).
    SQLITE_HEADER = b"SQLite format 3\x00"

    def is_database(self, path):
        """True when path is a SQLite database file."""
        try:
            with open(path, "rb") as f:
                return f.read(16) == self.SQLITE_HEADER
        except OSError:
            return False

    @staticmethod
    def schema_version():
        """This release's schema version, which the runner brings every copy to."""
        from opendmtq_tools.data import schema as data_schema
        return data_schema.Schema.load().version

    def _prepare_snapshot(self, path):
        """setup-db.php --snapshot, standing in: the restored copy at this release's schema, its tables made where it has
        none (the data layer's SQLite rendering of the schema, as the runner's versions make them). The server's /data is
        this sandbox's data/state."""
        here = os.path.join(self.data, "state", path[len("/data/"):])
        self.prepared.append(here)
        if self.prepare_fails:
            return done(*self.prepare_fails)
        if self.is_database(here):
            from opendmtq_tools.data import schema as data_schema
            s = data_schema.Schema.load()
            con = sqlite3.connect(here)
            try:
                for statement in s.create("sqlite"):
                    try:
                        con.execute(statement)
                    except sqlite3.OperationalError:
                        # A table from long ago without a column an index names: the real runner adds it first.
                        pass
                # The version's row where the copy is behind it (a backup of an earlier release, or of one with no versions).
                con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) SELECT ?, 'this release', 1, 'test' "
                            "WHERE NOT EXISTS (SELECT 1 FROM OdqSchema WHERE version = ?)", (s.version, s.version))
                con.commit()
            finally:
                con.close()
        return done(0, "opendmtq: the database is at this release's schema now\n")

    def _db_step(self, asked):
        """A step of cli/opendmtq_cli/db.py as the tools container answers it: a test's stand-in (steps[name](args)) or
        the step itself here, the container's /data as this sandbox's data folder; its answer the last line printed."""
        self.db_steps.append(asked)

        def here(value):
            if isinstance(value, dict):
                return {k: here(v) for k, v in value.items()}
            return value.replace("/data/", self.data + "/") if isinstance(value, str) else value

        stand_in = self.steps.get(asked["step"])
        answer = stand_in(asked["args"]) if stand_in else db.STEPS[asked["step"]](*[here(a) for a in asked["args"]])
        return done(0, "compose's own line\n" + json.dumps(answer) + "\n")

    def _check_php(self, args):
        """server/edge/check.php in the server's image, standing in (its answers as the real one gave them, read once
        from a run on made-up certificates): the folder compose mounts at the files' place is this PC's, the answer a
        test's (edge_check) or check_answer's; with --mark, owner.ok and owner.json written there when it passes and
        both removed when it does not, as the real check does."""
        def option(name):
            return args[args.index(name) + 1] if name in args else None

        # The mounts: "-v this:there[:ro]"; the files are named by their place there.
        mounts = {}
        for i, a in enumerate(args):
            if a == "-v":
                here, there = args[i + 1].split(":")[:2]
                mounts[there] = here

        def here(path):
            for there, local in mounts.items():
                if path.startswith(there + "/"):
                    return os.path.join(local, path[len(there) + 1:])
                if path == there:
                    return local
            raise AssertionError(f"the check names a path outside its mounts: {path}")

        files = {"cert": here(option("--cert")), "key": here(option("--key"))}
        if option("--ca"):
            files["ca"] = here(option("--ca"))
        host = option("--host")
        mark = here(option("--mark")) if option("--mark") else None
        self.edge_checks.append({"args": args, "files": files, "mark": mark})
        answer = self.edge_check(files, host) if self.edge_check else check_answer(files)
        if mark:
            if answer.get("ok"):
                digest = {k: hashlib.sha256(self.read_file(p)).hexdigest() for k, p in files.items()}
                with open(os.path.join(mark, "owner.ok"), "w") as f:
                    f.write(f"cert {digest['cert']}\nkey {digest['key']}\nca {digest.get('ca', '-')}\n")
                with open(os.path.join(mark, "owner.json"), "w") as f:
                    f.write(json.dumps(answer) + "\n")
            else:
                for name in ("owner.ok", "owner.json"):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(os.path.join(mark, name))
        return done(0 if answer.get("ok") else 1, "compose's own line\n" + json.dumps(answer) + "\n")

    @staticmethod
    def read_file(path):
        with open(path, "rb") as f:
            return f.read()

    def _edge_start(self):
        """server/edge/start.sh's choice, as the edge makes it at each start (read from the script): the owner's pair in
        data/https/serve/owner when each file is the one owner.ok names by its SHA-256 (ca.crt's "-" none) and nginx takes
        it (edge_refuses_owner: not), then edge-owner (owner.json) and owner-ca.crt (ca.crt, or none) in
        data/https/public; else neither, the server's own, and edge-plain when there is none of that either."""
        self.edge_starts += 1
        serve = os.path.join(self.data, "https", "serve")
        owner = os.path.join(serve, "owner")
        public = os.path.join(self.data, "https", "public")
        os.makedirs(public, exist_ok=True)

        def checked():
            try:
                lines = dict(line.split() for line in self.read_file(os.path.join(owner, "owner.ok")).decode().splitlines())
            except (OSError, ValueError):
                return False
            for name, file in (("cert", "server.crt"), ("key", "server.key"), ("ca", "ca.crt")):
                path = os.path.join(owner, file)
                if lines.get(name) == "-":
                    if os.path.exists(path):
                        return False
                elif not os.path.isfile(path) or hashlib.sha256(self.read_file(path)).hexdigest() != lines.get(name):
                    return False
            return True

        def gone(*names):
            for name in names:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(public, name))

        if all(os.path.isfile(os.path.join(owner, n)) for n in ("server.crt", "server.key")):
            if checked() and not self.edge_refuses_owner:
                gone("edge-plain")
                shutil.copyfile(os.path.join(owner, "owner.json"), os.path.join(public, "edge-owner"))
                if os.path.isfile(os.path.join(owner, "ca.crt")):
                    shutil.copyfile(os.path.join(owner, "ca.crt"), os.path.join(public, "owner-ca.crt"))
                else:
                    gone("owner-ca.crt")
                return
            if self.edge_refuses_owner:
                self.edge_log += ('nginx: [emerg] SSL_CTX_use_PrivateKey("/etc/opendmtq/https/owner/server.key") failed\n'
                                  "edge: the owner's certificate in data/https/serve/owner cannot be used (see above); the "
                                  "server's own instead\n")
        gone("edge-owner", "owner-ca.crt")
        if all(os.path.isfile(os.path.join(serve, n)) for n in ("server.crt", "server.key")):
            gone("edge-plain")
        else:
            with open(os.path.join(public, "edge-plain"), "w"):
                pass

    def _restore_job(self, line, folder):
        """The restore's shell lines in the tools container, as the container would run them: /data is this sandbox's data
        folder, /in the folder the restore unpacked the archive into. Each step its own way here: mkdir -p, cp, rm -f."""

        def here(path):
            # A container path on this machine.
            if path.startswith("/data/"):
                return os.path.join(self.data, path[len("/data/"):])
            if path.startswith("/in/"):
                return os.path.join(folder, path[len("/in/"):])
            raise AssertionError(f"the restore's line names a path outside /data and /in: {path}")

        for step in line.split("&&"):
            words = step.split()
            if words[:2] == ["mkdir", "-p"]:
                for path in words[2:]:
                    os.makedirs(here(path), exist_ok=True)
            elif words[0] == "cp":
                shutil.copyfile(here(words[1]), here(words[2]))
            elif words[:2] == ["rm", "-f"]:
                for path in words[2:]:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(here(path))
            else:
                raise AssertionError(f"the restore's line has a step this sandbox does not know: {step.strip()}")
        return ""

    def _keep_and_swap(self, live, restored):
        """python3 -I of keep_tokens.py, which the restore put beside the archive's files: the package's own module, on a database."""
        known, state = {}, "ok"
        if self.is_database(restored):
            self.tokens_kept, self.accounts_kept, self.webhooks_kept, known, state = keep_tokens.keep_all(live, restored)
        return json.dumps(dict(known, aside=keep_tokens.take_its_place(live, restored, state))) + "\n"

    def _repair(self, args):
        """What the repair says of the SQLite file (opendmtq_tools.repair file and before-start), by its own code on this sandbox's
        folders."""
        from opendmtq_tools import repair, server_data
        layout = server_data.Layout({"OPENDMTQ_DB": os.path.join(self.data, "state", "dmtq.db3"), "OPENDMTQ_APK": os.path.join(self.data, "apk"),
                                     "OPENDMTQ_BACKUPS": os.path.join(self.data, "backups"), "OPENDMTQ_CUSTOM": os.path.join(self.data, "custom")})
        return repair.before_start(layout) if args == ("before-start",) else repair.db_file.state(layout.db)

    def _tool(self, module, *args, extra_env=None, as_invoker=False, service="tools", capture=False, container_env=None):
        # What compose gets and what the module itself gets, together: the tests look at where each part is.
        self.tool_calls.append((module, args, {**(extra_env or {}), **(container_env or {})}))
        # The compose service each module ran in (the import has one of its own).
        self.tool_services.append((module, service))
        fn = self.tools.get(module)
        if module == "repair" and args in (("file",), ("before-start",)) and not fn:
            return done(0, json.dumps(self._repair(args)) + "\n")
        result = fn(args, extra_env or {}) if fn else 0
        # A stand-in's whole result as it is; an exit code, with nothing printed.
        return result if isinstance(result, subprocess.CompletedProcess) else done(result or 0)

    def _run(self, cmd, *args, **kwargs):
        # The one that names the most of the program's words.
        for prefix, result in sorted(self.programs.items(), key=lambda one: -len(one[0])):
            if tuple(cmd[:len(prefix)]) == prefix:
                # (A test's own stand-in for the program: a function of what it was called with.)
                return result(cmd, *args, **kwargs) if callable(result) else result
        # This copy's version, for the pages (system.code_version: its commit, its release's tag): no git checkout in a
        # test's folder.
        if cmd[:1] == ["git"] and ("log" in cmd or "rev-parse" in cmd):
            return done(1)
        # How a container's last start went, and its log (system.last_start), where a test has none of its own.
        if cmd[:3] == ["docker", "inspect", "-f"] and "{{.RestartCount}}" in cmd[3]:
            return done(0, "running 0 false 0 2026-12-04T06:00:00.0Z\n")
        if cmd[:3] == ["docker", "logs", "--timestamps"]:
            return done(0)
        raise AssertionError(f"a test ran an unexpected program: {cmd}")

    def _http(self, url, data=None, json_body=None, method=None, timeout=10, headers=None):
        self.urls.append(url)
        if url.endswith("/opendmtq/health.php"):
            if not self.healthy:
                return 0, b""
            host = self.env().get("PUBLIC_HOST", "")
            return 200, json.dumps({"ok": True, "host": host, "songs": 1, "players": 0,
                                    "patch": "1.003.005"}).encode()
        if url.endswith("/opendmtq/admin/login"):
            where = urllib.parse.urlsplit(url).hostname or ""
            bind = self.env().get("BIND_ADDRESS", "")
            loopback = where == "localhost" or where.startswith("127.")
            # A port published on one other address alone (BIND_ADDRESS): nothing answers on this PC's loopback.
            if loopback and bind and bind != "0.0.0.0" and not bind.startswith("127."):
                return 0, b""
            # A plain-HTTP visit to any other address than loopback, while HTTPS works (https_problem None), is sent
            # to the HTTPS door (server/entrypoint.sh): urllib follows it there and does not take the server's own
            # certificate, as a real server answers checks.http.
            if not loopback and self.https is None:
                return 0, b""
            return 200, b""
        return 0, b""

    def _powershell(self, script, timeout=60):
        self.scripts.append(script)
        if not self.windows:
            return None
        if "Get-NetFirewallRule" in script:
            return done(0, "none\r\n")
        # The elevated run of cli/firewall.ps1.
        return done(0, "exit 0\r\n")

    # ------------------------------------------------------------------ context

    def __enter__(self):
        self._stack = contextlib.ExitStack()
        s = self._stack
        paths = dict(ROOT=self.root, ENV_FILE=self.env_file, DATA=self.data)
        s.enter_context(mock.patch.multiple(
            system, **paths, compose=self._compose, tool=self._tool,
            container_state=lambda service="server": (self.state if service in ("server", "admin") else
                                                      ("running" if self.backing == "healthy" else self.backing)
                                                      if service in system.BACKING
                                                      else self.edge),
            health_of=lambda service: self.backing,
            require_docker=lambda: None, docker_problem=lambda: "", own_data_dirs=lambda *a, **k: None, first_build_notice=lambda: False,
            powershell=self._powershell, port_busy=lambda port: port in self.busy_ports, project_folder=lambda name: None,
            edge_holds=lambda port: port == self.edge_port, edge_ports=lambda: {self.edge_port} - {None}, admin_holds=lambda port: port == self.admin_port,
            docker_desktop=lambda: self.docker_desktop,
            cannot_tell=lambda: "Docker Desktop" if self.docker_desktop else "rootless Docker" if self.rootless else None))
        # This PC's own ports, of which nothing here is to depend.
        s.enter_context(mock.patch.multiple(ports, why_not=lambda port, address="0.0.0.0": "taken" if port in self.busy_ports else "",
                                            holder=lambda port: ""))
        s.enter_context(mock.patch.multiple(app, **paths, wait_builder=lambda since=None: self.built))
        # Compose's version asked again in each test (the command line asks it once a run).
        s.enter_context(mock.patch.object(system, "_compose_checked", []))
        # What an earlier test's containers ran.
        s.enter_context(mock.patch.object(system, "_ran", {}))
        s.enter_context(mock.patch.multiple(
            backup, DATA=self.data, ENV_FILE=self.env_file, BACKUPS=os.path.join(self.data, "backups"),
            DB=os.path.join(self.data, "state", "dmtq.db3"), KEYSTORE=os.path.join(self.data, "apk", "keystore"),
            # The tests' archives hold a few bytes for a database; RealDatabaseTest checks the real thing.
            database_problem=lambda archive: None))
        s.enter_context(mock.patch.multiple(checks, DATA=self.data, ENV_FILE=self.env_file, http=self._http,
                                            https_problem=lambda host: self.https))
        s.enter_context(mock.patch.multiple(env, detect_host=lambda: self.detected, has_address=lambda address: False, is_wsl=lambda: self.wsl))
        s.enter_context(mock.patch("subprocess.run", self._run))
        # No prompts: a test's stdin is not a terminal.
        s.enter_context(mock.patch("sys.stdin", io.StringIO()))
        s.enter_context(contextlib.redirect_stdout(self.out))
        s.enter_context(contextlib.redirect_stderr(self.err))
        return self

    def __exit__(self, *exc):
        self._stack.close()
        self._tmp.cleanup()
        return False
