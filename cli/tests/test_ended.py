"""Why a server ended as it started, from what it wrote (opendmtq_cli/ended.py): each log here as a server's own start wrote it.

CLI-344.
"""

import importlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from opendmtq_cli import db, ended, system

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(REPO, "host") not in sys.path:
    sys.path.append(os.path.join(REPO, "host"))

HTTPS = ("opendmtq: HTTPS on the public port too (own certificate); /opendmtq/admin and /opendmtq/api over HTTPS only, but from localhost on "
         "the server PC")
NO_SONGS = "opendmtq: no songs yet; add them with ./opendmtq import --songs <folder> or on the admin pages"
DAMAGED = "cannot prepare the database: SQLSTATE[HY000]: General error: 26 file is not a database"
REFUSED = 'cannot prepare the database: SQLSTATE[08006] [7] connection to server at "192.0.2.1", port 5432 failed: Network is unreachable'
ASKS = "Is the server running on that host and accepting TCP/IP connections?"


def stream(*lines, at=0):
    """A stream of `docker logs --timestamps`: its lines a tenth of a second apart, the first after `at` of them."""
    return "".join(f"2026-12-03T21:37:{10 + (at + i) // 10:02}.{(at + i) % 10}00000000Z {line}\n" for i, line in enumerate(lines))


def record(message, level="info"):
    """A line of the start's as LOG_FORMAT=json has it."""
    return ('{"time":"2026-12-03T21:37:41.098+00:00","level":"' + level + '","part":"all","logger":"start","message":"'
            + message.replace('"', '\\"').replace("\t", "\\t") + '"}')


class ContainerTest(unittest.TestCase):
    """A container's log, its exit status, and what they say of the end."""

    def words(self, out, err, code=1):
        return ended.of_log(ended.lines_of(out, err), code)

    def test_the_words_of_what_failed(self):
        self.assertEqual(self.words(stream(NO_SONGS, HTTPS), stream("opendmtq: " + DAMAGED, at=2)), DAMAGED)
        # Another server's database, a newer release's, a wrong setting: their own exit status each.
        self.assertEqual(self.words("", stream("opendmtq: ROLE=nothing names no part of the server: all, game, site, live or assets"), 2),
                         "ROLE=nothing names no part of the server: all, game, site, live or assets")

    def test_a_databases_words_in_several_lines(self):
        # Before, the last of them was looked at alone, which does not begin as the server's do: nothing was said.
        err = stream("opendmtq: " + REFUSED, "\t" + ASKS, at=1)
        self.assertEqual(self.words(stream(HTTPS), err), f"{REFUSED} {ASKS}")
        # The database's commands read the runner's words the same way.
        self.assertEqual(db.last_words(f"{HTTPS}\nopendmtq: {REFUSED}\n\t{ASKS}\n"), f"{REFUSED} {ASKS}")
        self.assertEqual((db.last_words("one\ntwo\n"), db.last_words("")), ("two", ""))

    def test_json_lines(self):
        out = stream(record(HTTPS), record("opendmtq: " + REFUSED, "warning"), record("\t" + ASKS, "warning"),
                     record("opendmtq: the database could not be prepared (setup-db.php ended with 1)", "warning"))
        self.assertEqual(self.words(out, ""), f"{REFUSED} {ASKS}")

    def test_what_is_no_reason_is_not_taken_for_one(self):
        # Ended from outside while the database was brought to this release: the last line is about something else (before: "the server
        # does not start: HTTPS on the public port too").
        for code in (137, 143):
            self.assertEqual(self.words(stream(NO_SONGS, HTTPS), "", code), "")
            self.assertEqual(self.words(stream(HTTPS), stream("opendmtq: could not prepare data/state/live; the live view cannot store video", at=1),
                                        code), "")
        # A program that ended without a word of the server's: an information line is none either.
        self.assertEqual(self.words(stream(HTTPS), stream("PHP Fatal error:  Allowed memory size exhausted", at=1), 255), "")
        # One that served, and ended later: what its start said is over.
        self.assertEqual(self.words(stream("opendmtq: all serving http://192.168.1.10:8791/ as uid 1000", at=3),
                                    stream("opendmtq: could not prepare data/state/live; the live view cannot store video", at=1)
                                    + stream("AH00052: child pid 41 exit signal Segmentation fault (11)", at=5)), "")

    def test_the_logs_end_as_it_is(self):
        log = ended.lines_of(stream(*(f"line {i}" for i in range(20)), "{not JSON", '["a list"]'), stream("an error", at=3))
        shown = ended.end_of([said for _, said in log], "all of it: ./opendmtq logs")
        self.assertEqual(shown.splitlines()[0], "The end of its log (all of it: ./opendmtq logs):")
        self.assertEqual(shown.splitlines()[1:], [f"  line {i}" for i in range(10, 20)] + ["  {not JSON", '  ["a list"]'])
        # In the order they were written, whichever stream each went to.
        self.assertEqual([said for _, said in log][3:5], ["line 3", "an error"])
        self.assertEqual(ended.end_of(["", " "], "x"), "Its log is empty (x)")

    def test_how_it_ended(self):
        self.assertEqual([ended.how(1), ended.how(137), ended.how(-9), ended.how(255), ended.how(137, memory=True)],
                         ["exit status 1", "ended from outside by signal 9", "ended from outside by signal 9", "exit status 255",
                          "there was not enough memory for it"])

    def test_one_that_docker_starts_again(self):
        # RESTART in .env: looked at between two ends, it runs; what the start before said is why.
        asked = []

        def run(cmd, **how):
            asked.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "running 0 false 3 2026-12-03T21:37:20.5Z\n" if cmd[1] == "inspect" else stream(HTTPS),
                                               "" if cmd[1] == "inspect" else stream("opendmtq: " + DAMAGED, at=1))

        with mock.patch.object(system, "container", lambda service: "c"), mock.patch.object(system.subprocess, "run", run):
            start = system.last_start()
        self.assertTrue(start["ended"])
        self.assertEqual(asked[1][asked[1].index("--until") + 1], "2026-12-03T21:37:20.5Z")
        self.assertEqual(ended.of_log(start["log"], start["code"]), DAMAGED)


class HostTest(unittest.TestCase):
    """The host program in the background: what its log got since it was started."""

    def test_what_it_stopped_with(self):
        why = "the database could not be prepared: " + DAMAGED
        log = ["2026-12-04 06:00:00 the database as it was before this release is kept as the backup x.tar.gz", f"2026-12-04 06:00:01 error: {why}"]
        self.assertEqual(ended.of_host_log(log, 1), why)
        # With the lines that came with it.
        self.assertEqual(ended.of_host_log(log + ["  one", "  two"], 1), f"{why}\n  one\n  two")
        # Ended from outside, or by an error it does not know: none.
        self.assertEqual(ended.of_host_log(log[:1], -9), "")
        self.assertEqual(ended.of_host_log(log[:1] + ["2026-12-04 06:00:01 the host program stopped", "Traceback (most recent call last):",
                                                      "OSError: [Errno 28] No space left on device"], 1), "")

    def test_start_says_it(self):
        from opendmtq_host import commands, output, server
        with tempfile.TemporaryDirectory() as logs, mock.patch.object(commands, "LOGS", logs), mock.patch.object(server, "LOGS", logs):
            path = os.path.join(logs, "host.log")
            with open(path, "w", encoding="utf-8") as f:
                # The run before this one, which was ended as it should.
                f.write("2026-12-03 06:00:00 error: a port another program holds\n2026-12-03 06:00:09 stopped\n")

            def start(does, code):
                """`start` with a program that does that in the background and ends with that status: what it says."""
                said = []

                def popen(*args, **how):
                    root, hook = logging.getLogger(), sys.excepthook
                    before, level = root.handlers[:], root.level
                    try:
                        server.setup_logging(True)
                        does()
                    except SystemExit:
                        pass
                    except OSError as e:
                        # (As Python does with one that nobody catches.)
                        sys.excepthook(type(e), e, e.__traceback__)
                    finally:
                        for handler in root.handlers:
                            handler.close()
                        root.handlers[:], sys.excepthook = before, hook
                        root.setLevel(level)
                    return mock.Mock(poll=lambda: code, returncode=code)

                values = {"PUBLIC_HOST": "192.168.1.10:8791"}
                with mock.patch.multiple(commands, require_settings=lambda: values, leave_port_80=lambda: None, programs=lambda: {},
                                         running_pid=lambda: None, check_folder=lambda: None, make_folders=lambda: None,
                                         wait_healthy=lambda values, gone: None, WINDOWS=False, version=lambda: "0.14.0",
                                         die=lambda message: (said.append(message), sys.exit(1))), \
                        mock.patch.object(commands.look, "banner", lambda version: None), mock.patch.object(commands.subprocess, "Popen", popen), \
                        mock.patch.object(output, "say", lambda line="": None):
                    with self.assertRaises(SystemExit):
                        commands.cmd_start(None)
                return said[0]

            why = "the database could not be prepared: " + DAMAGED
            self.assertEqual(start(lambda: output.die(why), 1), why)
            # Killed while its database was brought to this release (before: that the backup was made, as the reason).
            kept = "the database as it was before this release is kept as the backup x.tar.gz"
            said = start(lambda: logging.info(kept), -9)
            self.assertTrue(said.startswith(f"the server ended (ended from outside by signal 9) and gave no reason. The end of its log (all of it: {path}):\n"),
                            said)
            self.assertRegex(said, r"\n  \d{4}-\d\d-\d\d \d\d:\d\d:\d\d " + kept + "$")
            # Nothing of the runs before.
            self.assertNotIn("a port another program holds", said)
            # An error it does not know: in its log, which nobody saw before.
            def full():
                raise OSError(28, "No space left on device")
            self.assertIn("OSError: [Errno 28] No space left on device", start(full, 1))


class FullDiskTest(unittest.TestCase):
    """CLI-351: a full disk as one sentence, whoever met it: SQLite says of one, for a file beside its own that could not grow or be made, only
    that something went wrong."""

    def test_the_command_lines_and_the_tools_know_it_alike(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        sqlite_file = importlib.import_module("opendmtq_tools.data.sqlite_file")
        self.assertEqual((ended.FULL, ended.MAY_BE_FULL, ended.NO_ROOM), (sqlite_file.FULL, sqlite_file.MAY_BE_FULL, sqlite_file.NO_ROOM))
        for words in ("database or disk is full", "[Errno 28] No space left on device: '/data/state/.restoring.db3'", "[Errno 122] Disk quota exceeded",
                      "[WinError 112] There is not enough space on the disk", "tar: write error: No space left on device"):
            for error in (words, OSError(words)):
                self.assertTrue(ended.disk_full(error), words)
                self.assertEqual(ended.words(error), "the disk is full")
                self.assertEqual(sqlite_file.words(OSError(words)), ended.words(error))
        for free, want in ((40 * 1024, True), (ended.NO_ROOM, False)):
            with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=free)):
                for words in ("disk I/O error", "unable to open database file", "not an error"):
                    self.assertEqual((ended.disk_full(words, "/data/state"), sqlite_file.disk_full(words, "/data/state")), (want, want))
                    self.assertFalse(ended.disk_full(words))
                self.assertFalse(ended.disk_full("database disk image is malformed", "/data/state"))
        # What is none keeps its own words, and one without any its name.
        self.assertEqual([ended.words(e) for e in (OSError(13, "Permission denied"), KeyError(), "")],
                         ["[Errno 13] Permission denied", "KeyError", ""])


if __name__ == "__main__":
    unittest.main()
