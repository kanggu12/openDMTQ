"""Every command of ./opendmtq where a server has just begun or something it needs is missing: in a new folder, without Docker,
while Docker does not run, for a user who may not use it, and without a network. Each ends in words that say what there is to
do, the same ones whichever command it is, and none in a traceback (CLI-343).

The commands are the real program's, all of them: they are read from its own parser, so that a new one is here on its first day."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from . import sandbox  # noqa: F401  (the tools on the path, which made() reads the schema with)
from .test_backup import made

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(REPO, "host") not in sys.path:
    sys.path.append(os.path.join(REPO, "host"))

SET_UP_FIRST = "this server is not set up yet: run ./opendmtq setup first"
NO_DOCKER = {
    None: "Docker is not installed or not on PATH: https://docs.docker.com/engine/install/. To run without it: host/install.sh, then "
          "./opendmtq setup",
    "stopped": "Docker does not run: start it (sudo systemctl start docker, or Docker Desktop). It says: Cannot connect to the Docker daemon "
               "at unix:///var/run/docker.sock. Is the docker daemon running?",
    "denied": "this user may not use Docker: sudo usermod -aG docker $USER, then sign out of this computer and in again",
}

# What each command is run with, beside its own words: the ones that take something.
GIVEN = {
    "import": ["{files}"], "restore": ["{backup}"], "password": [], "expose": ["dmtq.example.test", "--no-firewall"],
    "setup": ["--from", "{files}", "--no-firewall", "--no-songs"], "delete-data": ["logs", "--yes"], "uninstall": ["--keep-data", "--yes"],
    "db test": ["postgres://opendmtq@192.168.1.20/opendmtq"], "db move": ["postgres://opendmtq@192.168.1.20/opendmtq"],
    "db set": ["postgres://opendmtq@192.168.1.20/opendmtq"], "db dump": ["{files}/dump.jsonl"], "db use": ["mariadb"],
    "cache test": ["redis://192.168.1.20:6379/0"], "cache use": ["redis://192.168.1.20:6379/0"], "settings set": ["METRICS", "off"],
    "settings unset": ["METRICS"], "https check": ["{files}/chain.pem", "{files}/key.pem"], "https use": ["{files}/chain.pem", "{files}/key.pem"],
    "signin add": ["keycloak"], "signin change": ["Office"], "signin test": ["Office"], "signin try": ["Office"], "signin on": ["Office"],
    "signin off": ["Office"], "signin remove": ["Office"], "signin order": ["Office"], "signin link": ["friend", "Office"],
    "signin unlink": ["friend", "Office"], "game lock": ["songs"], "game open": ["1", "songs"], "game close": ["1", "songs"],
    "game rule": ["1", "songs"], "game price": ["1", "100"], "game quest on": ["1"], "game quest off": ["1"], "game quest change": ["1"],
    "game quest remove": ["1"], "game quest done": ["1"], "game quest place": ["weekly"], "game quest order": ["weekly", "1"],
    "game mail send": ["Hello"], "game mail change": ["1", "--days", "3"], "game mail back": ["1"], "game mail remove": ["1"],
    "game mail opened": ["1"], "game mail on": ["welcome"], "game mail off": ["welcome"], "game player": ["1"],
}
# Some once more, with what makes them change something, or ask another server.
AGAIN = {"host 192.168.1.11": ["host", "192.168.1.11"], "name Friends": ["name", "Friends"], "port 18792": ["port", "18792"],
         "check --url": ["check", "--url", "http://192.168.1.20:8791"]}

# Docker as it is in each situation, for a PATH of the test's own: where it is missing there is none.
DOCKER = {
    "stopped": 'echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" >&2; exit 1',
    "denied": 'echo "permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock: Get '
              '\\"http://%2Fvar%2Frun%2Fdocker.sock/v1.47/info\\": dial unix /var/run/docker.sock: connect: permission denied" >&2; exit 1',
    # It runs, nothing was ever built here, and no registry answers.
    "offline": 'case " $* " in *" info "*|*" version "*) echo "29.0.0" ;; *" build "*|*" run "*|*" up "*|*" pull "*) echo "failed to solve: failed to fetch anonymous token: dial tcp: '
               'lookup auth.docker.io: no such host" >&2; exit 17 ;; *" inspect "*) echo "Error: No such object" >&2; exit 1 ;; esac',
}

# Runs in the folder, with that PATH: every command in a process of its own, forked from one that has the program loaded. Its standard
# input: what each is given, and the folder that has the situation's .env and data. Its output: each one's status and what it said.
DRIVER = r"""
import argparse, json, os, shutil, socket, sys, traceback
from unittest import mock
host = sys.argv[1] == "host"
sys.path[:0] = [os.path.join(os.getcwd(), folder) for folder in ("cli", "host")]
if host:
    # (The host program runs as a user of the computer, never as root, which a test in a container is.)
    os.geteuid = lambda: 1000
    from opendmtq_host import cli as program
else:
    from opendmtq_cli import app as program
from opendmtq_cli import discover, env, system

def leaves(parser, at=()):
    subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not subs or parser.get_default("fn"):
        yield " ".join(at)
    for action in subs:
        for name, sub in action.choices.items():
            yield from leaves(sub, at + (name,))

# Nothing here reaches a network, this PC's own neither: every connection is refused at once. (A datagram socket sends nothing as it
# is connected: the program finds this PC's address by one.)
def connect(self, address, real=socket.socket.connect):
    if self.family in (socket.AF_INET, socket.AF_INET6) and self.type & socket.SOCK_STREAM:
        raise ConnectionRefusedError(111, "Connection refused")
    return real(self, address)
socket.socket.connect = connect

given, again, template = json.loads(sys.stdin.read())
out = {}
# The program's own list of commands; the one that takes the folder away last.
commands = {command: command.split() + given.get(command, []) for command in leaves(program.parser())}
for command, argv in sorted({**commands, **again}.items(), key=lambda one: one[0] == "uninstall"):
    # The folder as the situation has it, whatever the command before made of it.
    for name in (".env", "data"):
        shutil.rmtree(name, ignore_errors=True)
        if os.path.isfile(name):
            os.remove(name)
    shutil.copytree(template, ".", dirs_exist_ok=True)
    r, w = os.pipe()
    pid = os.fork()
    if not pid:
        os.close(r)
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0); os.dup2(w, 1); os.dup2(w, 2)
        status = 99
        try:
            # No Windows beside this Linux: its firewall, its PowerShell and its users' folders are nobody's to ask here.
            with mock.patch.object(env, "is_wsl", lambda: False), mock.patch.object(system, "WINDOWS_POWERSHELL", "/nowhere"), \
                    mock.patch.object(discover, "search_dirs", lambda *a: [], create=True):
                status = program.main(argv) or 0
        except SystemExit as e:
            status = e.code if isinstance(e.code, int) else 1 if e.code else 0
        except BaseException:
            traceback.print_exc()
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(status)
    os.close(w)
    with os.fdopen(r, encoding="utf-8", errors="replace") as f:
        said = f.read()
    out[command] = [os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), said, os.path.exists(".env")]
print(json.dumps(out))
"""


class Situation:
    """A folder of this tree as a clone has it, new or set up, beside a Docker as it is in DOCKER (None: not installed)."""

    def __init__(self, docker, set_up, program="compose"):
        self.docker, self.set_up, self.program = docker, set_up, program

    def commands(self):
        """{a command: (its status, what it said, whether there is a .env after it)} of every command there."""
        with tempfile.TemporaryDirectory() as d:
            root, files, template, path = (os.path.join(d, name) for name in ("OpenDMTQ", "files", "template", "bin"))
            # What the command line reads of the tree: its own code a copy (it finds the folder by where it is), the rest as it is.
            shutil.copytree(os.path.join(REPO, "cli", "opendmtq_cli"), os.path.join(root, "cli", "opendmtq_cli"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy(os.path.join(REPO, "opendmtq"), root)
            shutil.copytree(os.path.join(REPO, "host", "opendmtq_host"), os.path.join(root, "host", "opendmtq_host"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("compose.yaml", "server", "tools", "docs"):
                os.symlink(os.path.join(REPO, name), os.path.join(root, name))
            for folder in (files, template, path):
                os.mkdir(folder)
            for name in ("python3", "sh", "env", "git", "openssl", "ip", "hostname", "id", "uname", "cat"):
                if shutil.which(name):
                    os.symlink(shutil.which(name), os.path.join(path, name))
            if self.docker:
                with open(os.path.join(path, "docker"), "w", encoding="utf-8") as f:
                    # Its own version and Compose's need no daemon.
                    f.write(f'#!/bin/sh\ncase "$*" in "compose version"*) echo 2.40.0; exit 0 ;; esac\n{DOCKER[self.docker]}\n')
                os.chmod(f.name, 0o755)
            for name in ("chain.pem", "key.pem", "game.apk"):
                with open(os.path.join(files, name), "w", encoding="utf-8") as f:
                    f.write("made up")
            # A database as 0.12 left it: the server was updated and did not start since.
            con = made(os.path.join(d, "dmtq.db3"), "0.12")
            con.execute("PRAGMA journal_mode = DELETE")
            con.close()
            archive = os.path.join(files, "opendmtq-server-backup-20261101-120000-manual.tar.gz")
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(os.path.join(d, "dmtq.db3"), arcname="dmtq.db3")
            if self.set_up:
                with open(os.path.join(template, ".env"), "w", encoding="utf-8") as f:
                    f.write("PUBLIC_HOST=192.168.1.10:18791\nLISTEN_PORT=18791\nADMIN_PASSWORD=made-up-pass\nCOMPOSE_PROJECT_NAME=odq-every-command\n")
                os.makedirs(os.path.join(template, "data", "state"))
                shutil.copy(os.path.join(d, "dmtq.db3"), os.path.join(template, "data", "state"))
                os.makedirs(os.path.join(template, "data", "content", "web", "patch", "phone_new"))
            given = {command: [word.format(files=files, backup=archive) for word in words] for command, words in GIVEN.items()}
            r = subprocess.run([sys.executable, "-c", DRIVER, self.program], cwd=root, input=json.dumps([given, {} if self.program == "host" else AGAIN, template]), capture_output=True, text=True,
                               env={"PATH": path, "HOME": d, "OPENDMTQ_NO_FIREWALL": "1", "LANG": "C.UTF-8"})
            if r.returncode != 0:
                raise AssertionError(r.stdout + r.stderr)
            return json.loads(r.stdout)


class EveryCommandTest(unittest.TestCase):
    """CLI-343."""

    def in_words(self, there):
        """No command ended in a traceback, and each that did not do its work said something."""
        self.assertGreater(len(there), 80)
        for command, (status, said, _) in there.items():
            self.assertNotIn("Traceback", said, command)
            self.assertNotEqual(status, 99, f"{command}: {said}")
            if status:
                self.assertTrue(said.strip(), command)

    def test_in_a_new_folder(self):
        from opendmtq_cli import app
        for docker, words in NO_DOCKER.items():
            with self.subTest(docker=docker):
                there = Situation(docker, set_up=False).commands()
                self.in_words(there)
                for command, (status, said, settings) in there.items():
                    name = command.split()[0]
                    if name == "doctor":
                        # It says everything that is missing at once.
                        self.assertIn(SET_UP_FIRST, said)
                        self.assertIn(words, said)
                    elif name == "backups":
                        self.assertEqual((status, said), (0, "no backups yet\n"))
                    elif command == "check --url":
                        # Another server: nothing of this one is asked.
                        self.assertNotIn(SET_UP_FIRST, said)
                    else:
                        self.assertEqual((status, said), (1, f"error: {words if name in app.BEFORE_SETUP else SET_UP_FIRST}\n"), command)
                    self.assertFalse(settings, f"{command} left a .env behind")

    def test_on_a_server_that_is_set_up(self):
        shows = ("backups", "doctor", "firewall", "host", "name", "port", "check --url")
        for docker, words in NO_DOCKER.items():
            with self.subTest(docker=docker):
                there = Situation(docker, set_up=True).commands()
                self.in_words(there)
                for command, (status, said, _) in there.items():
                    if command not in shows:
                        self.assertEqual((status, said), (1, f"error: {words}\n"), command)
                self.assertIn(words, there["doctor"][1])
                self.assertEqual([there[command][0] for command in ("host", "name", "port")], [0, 0, 0])

    def test_without_a_network(self):
        # Nothing was ever built or fetched here, and nothing can be.
        for set_up in (False, True):
            with self.subTest(set_up=set_up):
                there = Situation("offline", set_up).commands()
                self.in_words(there)
                self.assertIn("the first build needs the internet", there["setup"][1])
                if set_up:
                    self.assertIn("the first build needs the internet", there["game"][1])

    def test_without_containers(self):
        # A host install and the Windows zip: the same words of the setup. (Their programs are missing where this runs, which run,
        # setup and import say.)
        from opendmtq_host import cli
        there = Situation(None, set_up=False, program="host").commands()
        self.in_words(there)
        for command, (status, said, settings) in there.items():
            if command.split()[0] not in cli.BEFORE_SETUP:
                self.assertEqual((status, said.split(maxsplit=1)), (1, ["error", f"{SET_UP_FIRST}\n"]), command)
                self.assertFalse(settings, f"{command} left a .env behind")
        self.in_words(Situation(None, set_up=True, program="host").commands())
