"""The one look at the server's SQLite file that a start, a backup, a repair and a restore all go by (data/sqlite_file.py): every way
such a file goes bad is the same thing to each of them, and each names the way back (DB-213)."""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import unittest
from unittest import mock

from opendmtq_tools import repair, server_data
from opendmtq_tools.data import move, sqlite_file

from . import admin_db
from .spoil import KINDS, spoil


class SqliteFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        for folder in ("state", "backups"):
            os.makedirs(os.path.join(self.root, folder))
        self.good = os.path.join(self.root, "good.db3")
        admin_db.make(self.good)
        con = sqlite3.connect(self.good)
        con.execute("INSERT INTO Member (guid, udid, nickname) VALUES (7, 'a', 'Sena')")
        con.commit()
        con.close()
        self.db = os.path.join(self.root, "state", "dmtq.db3")
        shutil.copy(self.good, self.db)
        self.environ = {"OPENDMTQ_DB": self.db, "DATABASE_URL": "", "DATABASE_BACKEND": "",
                        **{f"OPENDMTQ_{n.upper()}": os.path.join(self.root, n) for n in ("backups", "apk", "custom", "logs", "content")}}

    def broken(self, kind):
        """The server's file put back whole, then gone bad that way."""
        for name in os.listdir(os.path.dirname(self.db)):
            path = os.path.join(os.path.dirname(self.db), name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        shutil.copy(self.good, self.db)
        spoil(self.db, kind)

    def backup(self, name, data=None):
        """An own backup with that file, or those bytes, for its database."""
        path = os.path.join(self.root, "backups", name)
        with tarfile.open(path, "w:gz") as tar:
            if data is None:
                tar.add(self.good, arcname="dmtq.db3")
            else:
                one = tarfile.TarInfo("dmtq.db3")
                one.size = len(data)
                tar.addfile(one, io.BytesIO(data))
        return name

    def ask(self, program, *args):
        """A module's command as a start runs it: (status, its words, what it says of a failure)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return program.main(list(args)), out.getvalue(), err.getvalue()

    def test_every_way_a_file_goes_bad_is_the_same_to_all(self):
        self.backup("opendmtq-server-backup-20261203-120000-daily.tar.gz")
        # A newer one that puts nothing back: what it was made of was damaged already. And one cut short.
        self.backup("opendmtq-server-backup-20261203-130000-stop.tar.gz", b"no database" * 900)
        with open(os.path.join(self.root, "backups", "opendmtq-server-backup-20261203-140000-stop.tar.gz"), "wb") as f:
            f.write(b"\x1f\x8b\x08\0")
        self.assertEqual(sqlite_file.state(self.db), ("ok", ""))
        self.assertEqual(json.loads(self.ask(repair, "before-start")[1]), {"damaged": None, "kept": "", "why": ""})
        for kind, want in KINDS.items():
            with self.subTest(kind):
                self.broken(kind)
                state, why = sqlite_file.state(self.db)
                self.assertEqual(state, want, why)
                self.assertEqual(json.loads(self.ask(repair, "file")[1]), [state, why])
                # A start: what is wrong, in one line, and the newest backup that puts the data back.
                found = json.loads(self.ask(repair, "before-start")[1])
                self.assertEqual(found, {"damaged": [why, "opendmtq-server-backup-20261203-120000-daily.tar.gz"] if want == "damaged" else None,
                                         "kept": "", "why": ""})
                self.assertNotIn("\n", why)
                # The repair.
                with mock.patch.dict(os.environ, self.environ):
                    result = repair.database(server_data.Layout())
                self.assertEqual(result, ("bad", why) if want == "damaged" else ("missing", "opendmtq-server-backup-20261203-120000-daily.tar.gz"))
                # A backup of it: none, and why, with the way back; of one that is not there, none to make.
                before = sorted(os.listdir(os.path.join(self.root, "backups")))
                status, said, words = self.ask(server_data, "backup")
                self.assertEqual((status, said), (1 if want == "damaged" else 0, ""))
                if want == "damaged":
                    self.assertEqual(words, f"no backup was made: the database is damaged ({why}). The newest backup puts the data back: "
                                            f"{repair.cli()} restore opendmtq-server-backup-20261203-120000-daily.tar.gz\n")
                self.assertEqual(sorted(os.listdir(os.path.join(self.root, "backups"))), before)
                # A restore: nothing to keep of it.
                self.assertEqual(move.live_file(self.db), (want, move.KEPT_NOTHING))

    def test_one_that_cannot_be_read_now_is_not_damaged(self):
        # It holds everything still: nothing is put in its place.
        with mock.patch.object(sqlite_file.os, "access", return_value=False):
            self.assertEqual(sqlite_file.state(self.db), ("denied", ""))
            with self.assertRaises(move.MoveError):
                move.live_file(self.db)
            with mock.patch.dict(os.environ, self.environ):
                self.assertEqual(repair.database(server_data.Layout()), ("denied", self.db))
        self.assertEqual(repair.words("database", "denied", "/data/state/dmtq.db3"), "the server may not read and write its database /data/state/dmtq.db3")
        with mock.patch.object(sqlite_file, "checked", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(sqlite_file.state(self.db), ("unknown", "database is locked"))

    def test_a_change_that_a_crash_left_half_made_is_no_damage(self):
        # A journal beside the file, which the next to write takes back: a look that only reads cannot, and says "unable to open".
        calls = []

        def checked(path, mode, full):
            calls.append(mode)
            if mode == "ro":
                raise sqlite3.OperationalError("unable to open database file")
            return "ok"
        with mock.patch.object(sqlite_file, "checked", checked):
            self.assertEqual((sqlite_file.state(self.db), calls), (("ok", ""), ["ro", "rw"]))

    def test_without_a_backup_the_way_on_is_a_new_one(self):
        for names in ((), ("opendmtq-server-backup-20261203-130000-uploaded.tar.gz",)):
            for name in names:
                self.backup(name)
            self.broken("text")
            found = json.loads(self.ask(repair, "before-start")[1])["damaged"]
            self.assertEqual(found, ["file is not a database", ""])
            self.assertEqual(repair.damaged_words(found),
                             "the database is damaged (file is not a database). No backup of this server's is here to put back; "
                             f"{repair.cli()} delete-data database --no-backup puts a new, empty database in its place and keeps the damaged one beside it")

    def test_the_database_deleted_where_it_is_damaged(self):
        # Nothing can be emptied in such a file, and no backup made of it: without one, it is kept beside a new one.
        for kind, want in KINDS.items():
            with self.subTest(kind):
                self.broken(kind)
                status, said, words = self.ask(server_data, "delete", "database", "--backup")
                self.assertEqual(status, 1 if want == "damaged" else 0, words)
                self.assertEqual(os.listdir(os.path.dirname(self.db)), [] if kind == "gone" else ["dmtq.db3"])
                with mock.patch.object(server_data.migrations, "command", return_value=None):
                    status, said, words = self.ask(server_data, "delete", "database")
                self.assertEqual((status, words), (0, ""))
                left = os.listdir(os.path.dirname(self.db))
                if want == "damaged":
                    self.assertRegex(said, r"^database: damaged \(.+\), kept as dmtq\.db3\.damaged-\d{8}-\d{6} beside a new, empty one\n")
                    self.assertRegex(" ".join(left), r"^dmtq\.db3\.damaged-\d{8}-\d{6}$")

    def test_two_set_aside_in_one_second_are_both_kept(self):
        names = set()
        for n in range(3):
            with open(self.db, "wb") as f:
                f.write(b"%d" % n)
            with open(self.db + "-wal", "wb") as f:
                f.write(b"its log")
            names.add(sqlite_file.set_aside(self.db))
        self.assertEqual(len(names), 3)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.db))), sorted([*names, *(n + "-wal" for n in names)]))

    def test_a_full_disk_is_said_as_one(self):
        # DB-215: SQLite says of a full disk "disk I/O error" or "unable to open database file", where a file beside its own could not grow or
        # be made: the disk is asked then.
        full, room = mock.Mock(free=40 * 1024), mock.Mock(free=40 * 1024 ** 2)
        for words, usage, want in (("database or disk is full", room, True), ("[Errno 28] No space left on device: '/x'", room, True),
                                   ("disk I/O error", full, True), ("disk I/O error", room, False), ("unable to open database file", full, True),
                                   ("file is not a database", full, False)):
            with self.subTest(words), mock.patch.object(sqlite_file.shutil, "disk_usage", return_value=usage):
                self.assertEqual(sqlite_file.disk_full(sqlite3.OperationalError(words), "/x"), want)
                self.assertEqual(sqlite_file.words(sqlite3.OperationalError(words), "/x"), "the disk is full" if want else words)
        self.assertTrue(sqlite_file.disk_full(OSError(122, "Disk quota exceeded")))
        # The start, whose backup of an older release's file has no room.
        with mock.patch.object(repair.server_data, "before_update", side_effect=sqlite3.OperationalError("database or disk is full")):
            self.assertEqual(json.loads(self.ask(repair, "before-start")[1]), {"damaged": None, "kept": "", "why": "the disk is full"})
        # And a backup by the command line.
        with mock.patch.object(server_data.tarfile, "open", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.ask(server_data, "backup"), (1, "", "no backup was made: the disk is full\n"))


if __name__ == "__main__":
    unittest.main()
