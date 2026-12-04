"""The server's port, looked at before anything starts on it: what has it already, and the ways on, on Docker Compose and on a host
install (CLI-347, DEP-402)."""

import importlib
import os
import re
import socket
import sys
import unittest
from unittest import mock

from opendmtq_cli import app, ports, system

from .sandbox import REPO, Sandbox, done

# What Docker says of a port it cannot publish: Docker Engine's, its proxy's, and Docker Desktop's on macOS and Windows.
TAKEN = (
    "Error response from daemon: failed to set up container networking: driver failed programming external connectivity on endpoint "
    "opendmtq-edge (5d4023b60ede): Bind for 0.0.0.0:8791 failed: port is already allocated\n",
    "Error response from daemon: driver failed programming external connectivity on endpoint opendmtq-edge (5d40): Error starting userland "
    "proxy: listen tcp4 0.0.0.0:8791: bind: address already in use\n",
    "Error response from daemon: Ports are not available: exposing port TCP 0.0.0.0:8791 -> 127.0.0.1:0: listen tcp 0.0.0.0:8791: bind: Only one "
    "usage of each socket address (protocol/network address/port) is normally permitted.\n")


class PortTest(unittest.TestCase):
    def listener(self, address="127.0.0.1", family=socket.AF_INET):
        """Something listening on a port of this PC's: its port."""
        s = socket.socket(family)
        self.addCleanup(s.close)
        s.bind((address, 0))
        s.listen()
        return s.getsockname()[1]

    @unittest.skipUnless(sys.platform == "linux", "the process is looked for in /proc")
    def test_a_port_that_is_taken_and_by_what(self):
        port = self.listener()
        # On every address of this PC, where a program has it on one of them; and by that program, which is this one.
        self.assertEqual(ports.why_not(port), "taken")
        self.assertRegex(ports.holder(port), rf"^\S.* \(process {os.getpid()}\)$")
        self.assertEqual(ports.words(port, "taken", "nginx (process 812)"), f"port {port} is taken on this computer by nginx (process 812)")
        # A program whose name this user is not told.
        with mock.patch.object(ports, "_linux", lambda port: (0, "")):
            self.assertEqual(ports.words(port, "taken", ports.holder(port)), f"port {port} is taken on this computer by another program")

    def test_a_port_that_is_free(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertEqual(ports.why_not(port), "")
        self.assertEqual(ports.holder(port) if sys.platform == "linux" else "", "")

    def test_a_connection_closed_a_moment_ago_does_not_hold_it(self):
        # A server that stopped leaves such for a minute: its next start is not refused its own port.
        s = socket.socket()
        # As every web server has it.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        there = socket.create_connection(("127.0.0.1", port))
        here, _ = s.accept()
        # The server's end first, which is the one that waits.
        here.close()
        there.close()
        s.close()
        self.assertEqual(ports.why_not(port), "")

    def test_an_address_that_is_not_here_and_a_port_the_system_keeps(self):
        self.assertEqual(ports.why_not(8791, "192.0.2.7"), "absent")
        self.assertIn("this computer has no address 192.0.2.7", ports.words(8791, "absent", address="192.0.2.7"))
        with mock.patch.object(socket.socket, "bind", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(ports.why_not(80), "denied")
        self.assertEqual(ports.words(80, "denied"), "the server may not have port 80: the system keeps it from this user's programs (those below 1024)")

    def test_windows_says_the_same_of_a_listener_of_a_kept_range_and_of_a_closed_connection(self):
        # Its answers are one number for two of them: its list of the listening programs tells them apart.
        for number, listening, want in ((10048, (4, "System"), "taken"), (10013, (4, ""), "taken"), (13, None, "denied"), (10048, None, "")):
            with self.subTest(number=number, listening=listening), mock.patch.object(ports, "WINDOWS", True), \
                    mock.patch.object(socket.socket, "bind", side_effect=OSError(number, "x")), mock.patch.object(socket.socket, "setsockopt"), \
                    mock.patch.object(ports, "_windows", lambda port, listening=listening: listening):
                self.assertEqual(ports.why_not(8791), want)
        with mock.patch.object(ports, "WINDOWS", True), mock.patch.object(ports, "_windows", lambda port: (1204, "nginx.exe")):
            self.assertEqual(ports.holder(80), "nginx.exe (process 1204)")
        with mock.patch.object(ports, "WINDOWS", True), mock.patch.object(ports, "_windows", lambda port: (4, "")):
            self.assertEqual(ports.holder(80), "process 4")

    def test_a_mac_names_it_by_lsof(self):
        with mock.patch.object(ports.sys, "platform", "darwin"), mock.patch.object(ports, "WINDOWS", False), \
                mock.patch.object(ports.subprocess, "run", return_value=done(0, "p501\ncnginx\nf6\n")):
            self.assertEqual(ports.holder(8791), "nginx (process 501)")

    def test_what_docker_says_of_it(self):
        for said in TAKEN:
            self.assertEqual(ports.docker_refused(said), "taken", said)
        self.assertEqual(ports.docker_refused("failed to bind host port 192.0.2.7:8791/tcp: cannot assign requested address"), "absent")
        self.assertEqual(ports.docker_refused("Error response from daemon: driver failed programming external connectivity: Error starting userland proxy: "
                                              "error while calling PortManager.AddPort(): cannot expose privileged port 80, you can add "
                                              "'net.ipv4.ip_unprivileged_port_start=80' to /etc/sysctl.conf"), "denied")
        # Docker Desktop on Windows, where Windows keeps a range of ports for itself.
        self.assertEqual(ports.docker_refused("Ports are not available: exposing port TCP 0.0.0.0:8791 -> 127.0.0.1:0: listen tcp 0.0.0.0:8791: bind: An "
                                              "attempt was made to access a socket in a way forbidden by its access permissions."), "denied")
        for other in ("", "no such image: opendmtq-server:local", "failed to solve: no space left on device"):
            self.assertEqual(ports.docker_refused(other), "", other)


class ComposeTest(unittest.TestCase):
    def ready(self, sb):
        sb.write("data/content/mobile/patch.txt", "x")
        return mock.patch.object(app, "have_game_data", return_value=True)

    def test_up_says_what_has_the_port_before_anything_is_started(self):
        for names, holder, who in (("web-1\n", "docker-proxy (process 9)", "the container web-1"), ("", "nginx (process 812)", "nginx (process 812)"),
                                   ("", "", "another program")):
            with self.subTest(who), Sandbox("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\n") as sb, self.ready(sb), \
                    mock.patch.object(ports, "holder", lambda port, holder=holder: holder):
                sb.busy_ports = {8791, 8792}
                sb.programs[("docker", "ps", "--filter", "publish=8791")] = done(0, names)
                self.assertEqual(sb.call(app.cmd_up), 1)
                self.assertIn(f"port 8791 is taken on this computer by {who}. Stop that, or move the server: ./opendmtq port 8793. "
                              "./opendmtq up starts it then", sb.output())
                self.assertEqual((sb.compose_calls, sb.tool_calls), ([], []))

    def test_its_own_containers_have_the_port(self):
        for own in ("edge_port", "admin_port"):
            with self.subTest(own), Sandbox("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\n") as sb, self.ready(sb):
                setattr(sb, own, 8791)
                sb.busy_ports = {8791}
                self.assertEqual(sb.call(app.cmd_up), 0, sb.output())

    def test_one_that_docker_alone_refuses(self):
        # It went to another between the look and Docker's start, or is taken where this command does not see it (Docker Desktop's machine):
        # Docker's words are this program's, and the edge without a network goes, which the next start would wait a minute for.
        real_compose, calls = system.compose, []

        def run(cmd, *args, **kwargs):
            if cmd[:2] != ["docker", "compose"]:
                return sb._run(cmd, *args, **kwargs)
            calls.append(cmd[2:])
            return done(1, "", self.said) if cmd[2:] and cmd[2] == "up" else done(0, "", "")
        for said, words in (*((one, "port 8791 is taken on this computer by the container web-1. Stop that, or move the server: ./opendmtq port 8792. "
                               "./opendmtq up starts it then") for one in TAKEN),
                            ("listen tcp4 192.0.2.7:8791: bind: cannot assign requested address",
                             "this computer has no address 192.0.2.7, which the server is to answer on alone (BIND_ADDRESS in .env)"),
                            ("cannot expose privileged port 80", "the system keeps it. ./opendmtq port 8792 moves the server to another; ./opendmtq up starts it then")):
            with self.subTest(said), Sandbox("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\nBIND_ADDRESS=192.0.2.7\n") as sb, \
                    mock.patch.object(system, "compose", real_compose), mock.patch.multiple(system, ensure_own_project=lambda: None, require_compose=lambda: None), \
                    mock.patch.object(system, "compose_env", lambda extra=None: {}), mock.patch("subprocess.run", run):
                self.said = said
                calls.clear()
                sb.programs[("docker", "ps", "--filter", "publish=8791")] = done(0, "web-1\n")
                self.assertEqual(sb.call(lambda args: system.compose("up", "-d", "--quiet-pull", "server", "builder", "admin", "edge")), 1)
                self.assertIn(words, sb.output())
                self.assertNotIn("daemon", sb.output())
                self.assertEqual(calls[-1], ["rm", "-sf", "edge"])

    def test_anything_else_docker_says_stays_as_it_says_it(self):
        real_compose = system.compose
        with Sandbox() as sb, mock.patch.object(system, "compose", real_compose), mock.patch.multiple(system, ensure_own_project=lambda: None, require_compose=lambda: None), \
                mock.patch.object(system, "compose_env", lambda extra=None: {}):
            sb.programs[("docker", "compose", "up")] = done(1, "", "no such image: opendmtq-server:local\n")
            self.assertEqual(sb.call(lambda args: system.compose("up", "-d", "edge")), 1)
            self.assertIn("no such image: opendmtq-server:local\n", sb.output())
            sb.programs[("docker", "compose", "up")] = done(0, "", "a warning of Compose's\n")
            sb.call(lambda args: system.compose("up", "-d", "edge"))
            self.assertIn("a warning of Compose's\n", sb.output())


class HostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(REPO, "host"))
        cls.server = importlib.import_module("opendmtq_host.server")

    def words(self, why, holder="", windows=False, port=8791):
        server = self.server
        with mock.patch.multiple(server, WINDOWS=windows, CLI="OpenDMTQ.exe" if windows else "./opendmtq"), \
                mock.patch.object(ports, "why_not", lambda p, address="0.0.0.0": why if p == port else ""), \
                mock.patch.object(ports, "holder", lambda port: holder):
            return server.port_problem({"PUBLIC_HOST": f"192.168.0.10:{port}", "LISTEN_PORT": str(port)})

    def test_a_start_says_what_has_the_port(self):
        # Before, it said "apache keeps stopping. Often another program holds port 8791 (another web server, Skype) or an antivirus blocks
        # Apache", after five tries.
        self.assertEqual(self.words(""), "")
        self.assertEqual(self.words("taken", "nginx (process 812)"),
                         "port 8791 is taken on this computer by nginx (process 812). Stop that, or move the server: ./opendmtq port 8792. "
                         "./opendmtq start starts it then")
        self.assertEqual(self.words("taken", windows=True), "port 8791 is taken on this computer by another program. Stop that, or move the server: "
                                                            "OpenDMTQ.exe port 8792. Start OpenDMTQ.exe then")
        self.assertEqual(self.words("denied", port=80), "the server may not have port 80: the system keeps it from this user's programs (those below 1024). "
                                                        "To move the server: ./opendmtq port 8791. ./opendmtq start starts it then")

    def test_it_is_the_first_thing_a_start_does_and_the_guess_is_gone(self):
        with open(os.path.join(REPO, "host", "opendmtq_host", "server.py"), encoding="utf-8") as f:
            source = f.read()
        prepare = source[source.index("    def prepare(self):"):]
        self.assertLess(prepare.index("port_problem(self.values)"), prepare.index("database_problem(self.values)"))
        self.assertFalse(re.search(r"Skype|Often another", source))

    def test_a_start_that_ends_there_leaves_no_number(self):
        # host.pid of one that ended is what a later process may be taken for the server by.
        import tempfile
        server = self.server
        with tempfile.TemporaryDirectory() as tmp:
            class Refused:
                def __init__(self, values, found):
                    pass

                def prepare(self):
                    raise SystemExit(1)
            with mock.patch.multiple(server, RUN=tmp, Server=Refused, programs=lambda: {}, check_folder=lambda: None, leave_port_80=lambda: None,
                                     forget_old_admin_port=lambda: {"PUBLIC_HOST": "192.168.0.10:8791"}, setup_logging=lambda to_file: None,
                                     check_address=lambda values: None, end_leftovers=lambda: None, end_with_this_program=lambda: None), \
                    self.assertRaises(SystemExit):
                server.cmd_run(None, {"PUBLIC_HOST": "192.168.0.10:8791"})
            self.assertNotIn("host.pid", os.listdir(tmp))


if __name__ == "__main__":
    unittest.main()
