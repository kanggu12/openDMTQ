"""Tests for backups and restores: what an archive holds and who can read it, what a restore keeps,
and that the server stops and comes back."""

import io
import json
import os
import re
import runpy
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from opendmtq_cli import app, backup, checks, db, keep_tokens, system

from .sandbox import REPO, Sandbox, done, game_database, killed_server


# The sandbox replaces it (its archives hold a few bytes for a database); the real one, for the tests of it.
REAL_DATABASE_PROBLEM = backup.database_problem
tempfile_folder = tempfile.TemporaryDirectory


def thirty(sb):
    """Thirty archives, as many as are kept; returns their names, oldest first."""
    return [sb.archive(f"data/backups/opendmtq-202601{i:02d}-120000-manual.tar.gz", {"dmtq.db3": f"old {i}".encode()})
            for i in range(1, 31)]


def put_back_said(why_not=None):
    """The tools container's `songs put-back` when done, as it prints it (tools/opendmtq_tools/songs.py, main()): the songs
    back, and their song list made, or why not."""
    said = {"put_back": "/in/custom", "rebuilt": why_not is None, "why_not": why_not}
    return done(0, json.dumps(said) + "\n")


class CreateTest(unittest.TestCase):
    def test_reports_the_archive_when_songs_were_added(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            sb.write("data/custom/ids.json", "{}")
            self.assertEqual(sb.call(app.cmd_backup), 0, sb.output())
            # Named for what it is, in the release's files' order and in lower case (API-42, DEP-57).
            self.assertRegex(sb.output(), r"backup data/backups/opendmtq-server-backup-\d{8}-\d{6}-manual\.tar\.gz")

    def test_the_newest_are_kept_whichever_way_they_are_named(self):
        # Thirty named before 0.11.0, then one named now: the oldest old one goes, never the new one, whatever the
        # names' order letter by letter.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            names = thirty(sb)
            path = backup.create("manual")
            kept = sb.backups()
            self.assertIn(os.path.basename(path), kept)
            self.assertNotIn(names[0], kept)
            self.assertIn(names[1], kept)

    def test_one_named_in_capitals_by_0_11_0s_first_builds_counts_by_its_time(self):
        # Thirty named before 0.11.0, the newest of them in capitals as 0.11.0's first builds named them, then one now:
        # the oldest goes, the one in capitals stays as one of the newest.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            names = thirty(sb)
            capitals = sb.archive("data/backups/OpenDMTQ-Server-Backup-20260201-120000-manual.tar.gz", {"dmtq.db3": b"c"})
            backup.create("manual")
            kept = sb.backups()
            self.assertIn(capitals, kept)
            self.assertNotIn(names[0], kept)
            self.assertNotIn(names[1], kept)

    def test_another_servers_data_is_kept_and_never_this_servers_newest(self):
        # Another server's data kept before a move replaced it (before-replace) stays until it is deleted by hand, as an
        # uploaded one does, and is never this server's newest backup (DB-170; before, the pruning took it in turn with
        # this server's own, and the repair's way back named it).
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            names = thirty(sb)
            other = sb.archive("data/backups/opendmtq-server-backup-20260101-000000-before-replace.tar.gz", {"dmtq.db3": b"o"})
            backup.create("manual")
            kept = sb.backups()
            self.assertIn(other, kept)
            self.assertNotIn(names[0], kept)
            newer = sb.archive("data/backups/opendmtq-server-backup-20991231-000000-before-replace.tar.gz", {"dmtq.db3": b"n"})
            self.assertNotEqual(backup.newest_own(), newer)
            self.assertTrue(backup.newest_own().endswith("-manual.tar.gz"), backup.newest_own())

    def test_each_kind_is_counted_alone(self):
        # CLI-340: thirty backups made as the server stopped, or before a reset, push out none of the owner's own, of the days' and of
        # the update before (before, the thirty newest of all stayed).
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            stops = [name.replace("-manual", "-stop") for name in thirty(sb)]
            for name in thirty(sb):
                os.rename(os.path.join(sb.data, "backups", name), os.path.join(sb.data, "backups", name.replace("-manual", "-stop")))
            others = [sb.archive(f"data/backups/opendmtq-server-backup-20251201-120000-{why}.tar.gz", {"dmtq.db3": b"o"})
                      for why in ("manual", "update-from-0.13.0", "auto", "before-restore")]
            made = os.path.basename(backup.create("stop"))
            self.assertEqual(sb.backups(), sorted([*stops[1:], *others, made]))

    def test_the_admin_pages_keep_the_same(self):
        # The rule is written twice, as the two packages do not import each other: over a long list of names they say the same.
        from opendmtq_tools import server_data
        whys = ["auto", "admin", "manual", "stop", "deploy", "uploaded", "before-replace", "before-player-reset", "before-delete", "update",
                "update-from-0.12.0", "update-from-0.13.0", "update-from-0.13.0-2", "before-restore-3"]
        names = [f"{start}2026{n // 28 % 12 + 1:02d}{n % 28 + 1:02d}-{n:06d}-{whys[n * n % len(whys)]}.tar.gz" for n in range(900)
                 for start in (("opendmtq-", "opendmtq-server-backup-", "OpenDMTQ-Server-Backup-")[n % 3],)]
        names += ["notes.txt", "opendmtq-old.tar.gz", "someone-else.tar.gz"]
        self.assertGreater(len(backup.old_backups(names)), 100)
        self.assertEqual(backup.old_backups(names), server_data.old_backups(names))
        self.assertEqual((backup.KEPT_DAILY, backup.KEPT_EACH), (server_data.KEPT_DAILY, server_data.KEPT_EACH))

    def test_a_disk_that_fills_up_leaves_no_half_archive(self):
        # Under the final name it would be listed as the newest backup and push a good one out.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            with mock.patch("tarfile.TarFile.add", side_effect=OSError(28, "No space left on device")):
                with self.assertRaises(SystemExit):
                    backup.create("stop")
            self.assertEqual(os.listdir(os.path.join(sb.data, "backups")), [])
            # A full disk's own words.
            self.assertIn("no backup was made: the disk is full", sb.output())

    def test_archive_and_its_folder_are_private(self):
        # Archives hold the signing key, its password and the passwords from .env.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            # A folder from an earlier version, readable by everyone.
            os.makedirs(os.path.join(sb.data, "backups"), mode=0o755)
            path = backup.create("manual")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)


# The tables 0.12.0 and 0.13.0 add: a backup of an earlier release has none of them, and the restore's migrations make
# them in the restored copy before the keep rules write there.
NEW_IN_0_12 = ("OdqSchema", "ServerState", "ServerKey", "AdminSession", "SignInTry", "OneTimeLink", "ShownOnce", "AuditLog",
               "Job", "Lease", "OdqLock")
NEW_IN_0_13 = ("IdentityProvider", "IdentityLink", "SignInFlow", "SignInEvent")


def made(path, release="now", without=()):
    """A game database as a release's server leaves it (the data layer's SQLite rendering of the schema, which is the
    server's own statements word for word): this release's whole, at the schema's version, 0.12's (none of NEW_IN_0_13, at
    version 1) or 0.11's (none of NEW_IN_0_12 either), each without the tables named; the connection left open, in
    write-ahead mode as the server has it."""
    from opendmtq_tools.data import schema as data_schema
    s = data_schema.Schema.load()
    skip = set(without) | {"now": set(), "0.12": set(NEW_IN_0_13), "0.11": set(NEW_IN_0_12 + NEW_IN_0_13)}[release]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA wal_autocheckpoint = 0")
    for statement in s.create("sqlite", tables=[t.name for t in s.tables if t.name not in skip]):
        con.execute(statement)
    for version in {"now": range(1, s.version + 1), "0.12": (1,), "0.11": ()}[release]:
        con.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, 'a release', 1, 'test')", (version,))
    con.commit()
    return con


class RealDatabaseTest(unittest.TestCase):
    """With real SQLite files, for what the file's side files and contents decide."""

    def database(self, path, rows=1):
        """A small game database; the connection is left open and in write-ahead mode."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        con = sqlite3.connect(path)
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA wal_autocheckpoint = 0")
        con.execute("CREATE TABLE Member (id)")
        con.execute("CREATE TABLE Play (pattern_id, user_id, score)")
        con.executemany("INSERT INTO Play VALUES (?, 1, 100)", [(i,) for i in range(rows)])
        con.commit()
        return con

    def test_a_stopped_server_left_commits_in_the_log(self):
        # A container's last handle is killed, not closed: recent scores are only in dmtq.db3-wal.
        with Sandbox() as sb:
            con = self.database(os.path.join(sb.data, "state", "dmtq.db3"), rows=5)
            self.assertTrue(os.path.getsize(backup.DB + "-wal") > 0)
            path = backup.create("stop")
            con.close()
            with tarfile.open(path) as tar:
                tar.extract("dmtq.db3", sb.root, filter="data")
            out = sqlite3.connect(os.path.join(sb.root, "dmtq.db3"))
            self.assertEqual(out.execute("SELECT COUNT(*) FROM Play").fetchone()[0], 5)
            out.close()

    def test_restore_removes_the_old_log(self):
        # Left there, SQLite would apply the old database's log to the restored file.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/state/dmtq.db3-wal", b"old log")
            sb.write("data/state/dmtq.db3-shm", b"old index")
            sb.write("data/state/dmtq.db3-journal", b"old journal")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"old"})
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"old")
            for end in ("-wal", "-shm", "-journal"):
                self.assertFalse(os.path.exists(backup.DB + end), end)

    def live(self, sb):
        """The server's database of now, at this release's schema; the connection left open (its newest rows only in
        its log, as a running server leaves them)."""
        return made(backup.DB)

    def archived(self, sb, fill=None, release="0.11", without=()):
        """A backup archive of an older server's database, filled by fill(con) when given: its file name."""
        with tempfile_folder() as tmp:
            old = made(os.path.join(tmp, "old.db3"), release=release, without=without)
            if fill:
                fill(old)
                old.commit()
            # Its last connection closed: everything is in the file itself.
            old.close()
            with open(os.path.join(tmp, "old.db3"), "rb") as f:
                content = f.read()
        return sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": content})

    @staticmethod
    def with_tokens(con, *ids):
        """API tokens in a database, as the admin pages keep them (their ids only matter here)."""
        con.executemany("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES (?, 'n', 'read', 'h', "
                        "'admin', 1, 1)", [(i,) for i in ids])
        con.commit()

    @staticmethod
    def rows_in(path, statement):
        """A statement's rows in a database file."""
        con = sqlite3.connect(path)
        try:
            return con.execute(statement).fetchall()
        finally:
            con.close()

    def test_a_restore_keeps_todays_api_tokens(self):
        # A token revoked since the backup stays revoked, one made since keeps working: as the admin pages' restore does.
        with Sandbox() as sb:
            live = self.live(sb)
            # Five plays now, against the backup's one.
            live.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, played_at) VALUES (1, ?, 9, 1)",
                             [(n,) for n in range(5)])
            # Made since, and still only in the live database's log: the newest is read from there.
            self.with_tokens(live, "made_since")
            name = self.archived(sb, lambda old: (self.with_tokens(old, "revoked_since"),
                                                  old.execute("INSERT INTO PlayLog (user_id, pattern_id, score, played_at) "
                                                              "VALUES (1, 1, 9, 1)")))
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            live.close()
            self.assertEqual(self.rows_in(backup.DB, "SELECT id FROM ApiToken"), [("made_since",)])
            self.assertEqual(sb.tokens_kept, 1)
            # The restored database itself, its plays, is the backup's.
            self.assertEqual(self.rows_in(backup.DB, "SELECT COUNT(*) FROM PlayLog"), [(1,)])
            # Nothing of the job is left beside the database.
            self.assertEqual(sorted(os.listdir(os.path.join(sb.data, "state"))), ["dmtq.db3"])

    def test_a_restore_prepares_the_backups_database_first(self):
        # CLI-217: the backup's database brought to this release's schema by the migrations' runner, in the server's
        # image, before the keep rules write there; then the old file's log, journal and the runner's lock go and the copy
        # takes its place.
        with Sandbox() as sb:
            self.live(sb).close()
            name = self.archived(sb)
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            lines = [" ".join(c) for c in sb.compose_calls]
            copy = next(i for i, l in enumerate(lines) if "cp /in/dmtq.db3 /data/state/.restoring.db3" in l)
            runner = next(i for i, l in enumerate(lines) if "--snapshot /data/.restoring.db3" in l)
            keep = next(i for i, l in enumerate(lines) if "--entrypoint python3 tools -I /in/keep_tokens.py /data/state/dmtq.db3 /data/state/.restoring.db3" in l)
            self.assertLess(copy, runner)
            self.assertLess(runner, keep)
            self.assertIn("--entrypoint php server /opt/opendmtq/game/bin/setup-db.php --snapshot", lines[runner])
            # Nothing of the copy stays, the migrations' lock neither.
            self.assertEqual([n for n in os.listdir(os.path.dirname(backup.DB)) if "restoring" in n], [])
            # The schema this copy has, which the image's data layer reads (the install's folder is the sandbox's here).
            self.assertIn(f"{sb.root}/server/schema:/opt/opendmtq-schema:ro", lines[keep])
            self.assertEqual(sb.prepared, [os.path.join(sb.data, "state", ".restoring.db3")])
            # The restored file is at this release's schema, with the tables later releases add.
            self.assertEqual(self.rows_in(backup.DB, "SELECT MAX(version) FROM OdqSchema"), [(sb.schema_version(),)])

    def test_a_backup_the_runner_cannot_prepare_changes_nothing(self):
        # CLI-217: a backup of a newer release (the runner's exit 4), or one it cannot read: said, the copy gone, the
        # database of now untouched, the server started again as it was found.
        for code, said in ((4, "cannot be restored here: it was made by a newer OpenDMTQ"),
                           (1, "cannot be restored: its database could not be prepared")):
            with Sandbox() as sb:
                live = self.live(sb)
                self.with_tokens(live, "today")
                live.close()
                before = sb.read("data/state/dmtq.db3")
                name = self.archived(sb)
                sb.state = "running"
                sb.prepare_fails = (code, "", "opendmtq: This database was prepared by a newer OpenDMTQ (version 9).\n")
                self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1)
                self.assertIn(f"{name} {said}", sb.output())
                self.assertIn("nothing changed", sb.output())
                self.assertEqual(sb.read("data/state/dmtq.db3"), before)
                self.assertFalse(os.path.exists(os.path.join(sb.data, "state", ".restoring.db3")))
                self.assertEqual(sb.state, "running")

    def test_a_restore_keeps_todays_game_sign_ins(self):
        # A game signed in now goes on signing after the restore with the key its login gave it; the backup's sign-ins
        # sign nothing: as the admin pages' restore does.
        with Sandbox() as sb:
            live = self.live(sb)
            live.execute("INSERT INTO SignIn (access, puid, at, key, guid) VALUES ('today', '7', 2, 'k2', 7)")
            live.commit()
            live.close()

            def fill(old):
                # The backup's player 7, its account as the platform's login makes it (server/game/src/platform.php).
                self.with_players(old, ("7", "7"))
                old.execute("INSERT INTO SignIn (access, puid, at, key, guid) VALUES ('from_the_backup', '7', 1, 'k1', 7)")
            name = self.archived(sb, fill)
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT access, key, guid FROM SignIn"), [("today", "k2", 7)])

    @staticmethod
    def with_players(con, *pairs):
        """Players in a game database as the game server makes them: (puid, guid) each, as text."""
        con.executemany("INSERT INTO Member (id, puid, guid) VALUES (?, ?, ?)", [(int(p), p, g) for p, g in pairs])
        con.commit()

    def test_a_restore_never_takes_the_highest_player_number_back(self):
        # As the admin pages' restore (CLI-96): the larger of today's highest number handed out and the backup's, the
        # table made for a backup from before it.
        for backup_last, today, want in ((9, 12, 12), (None, 12, 12), (20, 12, 20)):
            with Sandbox() as sb:
                live = self.live(sb)
                live.execute("INSERT INTO MemberNumber (last) VALUES (?)", (today,))
                live.commit()
                live.close()
                if backup_last is None:
                    name = self.archived(sb, without=("MemberNumber",))
                else:
                    name = self.archived(sb, lambda old: old.execute("INSERT INTO MemberNumber (last) VALUES (?)",
                                                                     (backup_last,)))
                self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
                self.assertEqual(self.rows_in(backup.DB, "SELECT last FROM MemberNumber"), [(want,)], (backup_last, today))

    def test_a_restore_keeps_only_the_sign_ins_of_players_the_backup_has(self):
        # As the admin pages' restore: a player of the backup's and an account of its not logged in yet stay; a player made
        # since (the server gives their number to the next new phone) and an account moved onto another player since
        # go (CLI-91; before, it kept every sign-in of now).
        with Sandbox() as sb:
            live = self.live(sb)
            live.executemany("INSERT INTO SignIn (access, puid, at, key, guid) VALUES (?, ?, 2, ?, ?)",
                             [("player 7", "7", "k7", 7), ("account 9, no login yet", "9", None, None),
                              ("player 12", "12", "k12", 12), ("account 8 as player 7", "8", "k8", 7)])
            live.commit()
            live.close()
            name = self.archived(sb, lambda old: self.with_players(old, ("7", "7"), ("8", "8"), ("9", "9")))
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(sorted(r[0] for r in self.rows_in(backup.DB, "SELECT access FROM SignIn")),
                             ["account 9, no login yet", "player 7"])

    def test_a_backup_from_before_the_tokens_gets_their_table(self):
        with Sandbox() as sb:
            live = self.live(sb)
            self.with_tokens(live, "today")
            live.close()
            name = self.archived(sb, without=("ApiToken",))
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT id FROM ApiToken"), [("today",)])

    def test_a_restore_on_a_new_machine_keeps_the_backups_tokens(self):
        # DB-143: nothing live to keep (a new machine, a move by a backup and its restore): the backup's tokens are the
        # server's own then, and the owner's scripts and programs go on with them.
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_tokens(old, "from_the_backup"))
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT id FROM ApiToken"), [("from_the_backup",)])
            # The restore's log says the backup's stayed (keep_tokens.py: None), not a count of today's.
            self.assertIsNone(sb.tokens_kept)

    @staticmethod
    def with_accounts(con, *accounts):
        """Site accounts in a database, as the admin pages keep them: (ID, password hash) each."""
        con.executemany("INSERT INTO SiteUser (name, pass, created_at, guid) VALUES (?, ?, 1, 7)", accounts)
        con.commit()

    def test_a_restore_keeps_todays_accounts(self):
        # An account deleted since the backup stays deleted, a password changed since stays changed, one made since
        # stays: who may sign in is today's, as the admin pages' restore keeps it.
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_accounts(old, ("deleted_since", "h1"), ("sena", "old password")))
            live = self.live(sb)
            self.with_accounts(live, ("sena", "new password"), ("made_since", "h2"))
            # Signed out everywhere else since (SRV-56): the moment kept with the account.
            live.execute("UPDATE SiteUser SET signed_out_at = 1767225600 WHERE name = 'sena'")
            live.commit()
            live.close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(sorted(self.rows_in(backup.DB, "SELECT name, pass, guid, signed_out_at FROM SiteUser")),
                             [("made_since", "h2", 7, None), ("sena", "new password", 7, 1767225600)])
            self.assertEqual(sb.accounts_kept, 2)

    def test_a_server_with_no_account_yet_takes_the_backups(self):
        # A move to a new machine: nothing of its own to keep, and every player of the backup still signs in.
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_accounts(old, ("sena", "h1")))
            self.live(sb).close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT name, pass, guid FROM SiteUser"), [("sena", "h1", 7)])
            self.assertIsNone(sb.accounts_kept)

    def test_a_restore_says_what_did_not_come_and_what_is_to_be_entered_again(self):
        # CLI-300: what the data layer says of the kept, in lines with the commands there are for it: from the SQLite file's job, and
        # from the network database's step. Nothing where all of it came.
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_accounts(old, ("deleted_since", "h1"), ("sena", "h2"), ("also", "h3")))
            live = self.live(sb)
            self.with_accounts(live, ("sena", "h2"))
            live.close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertIn("not taken from the backup, as this server keeps its own accounts and sign-in services: 2 accounts. To have the "
                          "backup's: ./opendmtq delete-data database, then the restore again", sb.output())
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_accounts(old, ("sena", "h2")))
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertNotIn("the backup", sb.output())
        known = {"accounts_left": 1, "providers_left": ["Keycloak", "Directory"], "providers_named": [["Google", "Google 2"]],
                 "secrets": [{"name": "Google 2", "kind": "oidc", "secrets": ["client_secret"]}, {"name": "Samba", "kind": "ldap", "secrets": ["bind_password"]}]}
        self.assertEqual(backup.kept_words(known, "./opendmtq"), [
            "not taken from the backup, as this server keeps its own accounts and sign-in services: 1 account, the sign-in service Keycloak, the "
            "sign-in service Directory. To have the backup's: ./opendmtq delete-data database, then the restore again",
            "this server has a sign-in service of the same name already: the backup's is called Google 2 here",
            "people can sign in with Google 2 once its client secret is entered again, as a backup does not hold the key that opens it: "
            "./opendmtq signin change \"Google 2\" --client-secret-file -",
            "people can sign in with Samba once the password of its service account is entered again, as a backup does not hold the key that "
            "opens it: ./opendmtq signin change \"Samba\" --bind-password-file -"])
        # Tools of a release that says nothing of it yet.
        self.assertEqual((backup.kept_words({}, "./opendmtq"), backup.known_of("webhooks kept: 2\n"), backup.known_of("")), ([], {}, {}))

    def test_the_keep_rules_are_the_data_layers_own(self):
        # CLI-218: the rules live once, in the data layer (data/move.py), the admin pages' restore's too: the restore's
        # script calls them and holds no table or statement of its own (it had copies of four tables' statements, which
        # three tests kept equal to the server's and the admin pages').
        with open(keep_tokens.__file__, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("move.live_file(", text)
        self.assertIn("move.put_kept(", text)
        for word in ("CREATE TABLE", "INSERT INTO", "DELETE FROM", "SELECT "):
            self.assertNotIn(word, text)

    def test_a_restore_keeps_the_keys_and_sessions_of_now(self):
        # CLI-218: what a backup leaves out (the site's and the admin pages' keys, their sessions, the one-time links) is
        # today's after a restore: nobody signed out, no key brought back; the server's own state today's too, the
        # backup's notice with it.
        with Sandbox() as sb:
            live = self.live(sb)
            live.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('site_cookie', 'key of now', 1)")
            live.execute("INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES ('s1', 'admin', 1, 4102444800)")
            live.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', '{\"host\": \"now\"}', 1)")
            live.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"id of now\"', 1)")
            live.commit()
            live.close()

            def fill(old):
                old.execute("INSERT INTO ServerKey (name, secret, made_at) VALUES ('site_cookie', 'key of then', 1)")
                old.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('notice', '{\"text\": \"then\"}', 1)")
                old.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', '{\"host\": \"then\"}', 1)")
                old.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"id of then\"', 1)")
            name = self.archived(sb, fill, release="0.12")
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT secret FROM ServerKey"), [("key of now",)])
            self.assertEqual(self.rows_in(backup.DB, "SELECT id_hash FROM AdminSession"), [("s1",)])
            self.assertEqual(sorted(self.rows_in(backup.DB, "SELECT name, value FROM ServerState")),
                             [("address", '{"host": "now"}'), ("db_id", '"id of now"'), ("notice", '{"text": "then"}')])
            # The file gone, then restored: the backup's id with its data (DB-180; before, a database with none).
            os.remove(backup.DB)
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.rows_in(backup.DB, "SELECT value FROM ServerState WHERE name = 'db_id'"), [('"id of then"',)])

    @staticmethod
    def with_webhooks(con, *urls, queued=True):
        """Webhooks in a database, as the admin pages keep them, with what their loop knew and a message waiting for each."""
        con.executemany("INSERT INTO Webhook (url, kind, lang, events, made_at) VALUES (?, 'slack', 'en', 'maint_on', 1)", [(u,) for u in urls])
        if queued:
            con.execute("""INSERT INTO WebhookState (name, value) VALUES ('state', '{"gen": "old", "rev": 3, "cursor": 1, "air": {"7": {"began": 1, "rec": 1, "name": "Sena", "seen": 1}}}')""")
            con.execute("INSERT INTO WebhookTop (pattern_id, user_id, score) VALUES (11, 7, 900000)")
            con.executemany("INSERT INTO WebhookMessage (hook, key, kind, event, made_at, next_at) VALUES (?, ?, 'maint_on', '{}', 1, 1)",
                            [(i + 1, f"maint_on:{i}") for i in range(len(urls))])
        con.commit()

    def webhooks_in(self, path):
        """A database's webhooks by address, and how many rows its loop's state, chart #1s and queue hold."""
        return (sorted(r[0] for r in self.rows_in(path, "SELECT url FROM Webhook")),
                [self.rows_in(path, f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("WebhookState", "WebhookTop", "WebhookMessage")])

    def test_a_restore_keeps_todays_webhooks_and_sends_nothing_of_the_backups(self):
        # A webhook deleted since stays deleted, one added since stays; what the backup's loop knew (who was on air) and
        # had waiting goes, so that the restored database is looked at anew and nothing old is sent: as the admin pages'
        # restore does it.
        with Sandbox() as sb:
            name = self.archived(sb, lambda old: self.with_webhooks(old, "https://chat.example/hooks/deleted-since"))
            live = self.live(sb)
            live.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, played_at) VALUES (1, ?, 9, 1)",
                             [(n,) for n in range(5)])
            self.with_webhooks(live, "https://chat.example/hooks/added-since", queued=False)
            live.close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.webhooks_in(backup.DB), (["https://chat.example/hooks/added-since"], [0, 0, 0]))
            self.assertEqual(sb.webhooks_kept, 1)

    def backup_with_a_webhook(self, sb):
        """A backup whose database has a webhook, what its loop knew and a message waiting: the archive's name."""
        return self.archived(sb, lambda old: self.with_webhooks(old, "https://chat.example/hooks/from-the-backup"))

    def test_a_restore_on_a_server_with_players_and_no_webhooks_brings_none_back(self):
        # Every webhook deleted since on a server in use: none comes back, its chat hears nothing more from here.
        with Sandbox() as sb:
            name = self.backup_with_a_webhook(sb)
            live = self.live(sb)
            live.execute("INSERT INTO Member (id, udid, guid) VALUES (7, 'device-7', '7')")
            live.commit()
            live.close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.webhooks_in(backup.DB), ([], [0, 0, 0]))
            self.assertEqual(sb.webhooks_kept, 0)

    def test_a_server_with_nothing_of_its_own_takes_the_backups_webhooks(self):
        # A move to a new machine (no webhook, account or player yet): the backup's webhooks come with it, as its accounts
        # do, and nothing it had waiting is sent (ADM-171; before, it dropped them).
        with Sandbox() as sb:
            name = self.backup_with_a_webhook(sb)
            self.live(sb).close()
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.webhooks_in(backup.DB), (["https://chat.example/hooks/from-the-backup"], [0, 0, 0]))
            self.assertIsNone(sb.webhooks_kept)
        # Nothing at all yet (no database): the same.
        with Sandbox() as sb:
            name = self.backup_with_a_webhook(sb)
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(self.webhooks_in(backup.DB), (["https://chat.example/hooks/from-the-backup"], [0, 0, 0]))

    def problem_of(self, content):
        with Sandbox() as sb:
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": content})
            return REAL_DATABASE_PROBLEM(os.path.join(sb.data, "backups", name))

    def test_what_a_restore_refuses(self):
        self.assertIn("cannot be read", self.problem_of(b"this is no database, and long enough to read as one"))
        with tempfile_folder() as tmp:
            con = sqlite3.connect(os.path.join(tmp, "other.db3"))
            con.execute("CREATE TABLE something (x)")
            con.commit()
            con.close()
            with open(os.path.join(tmp, "other.db3"), "rb") as f:
                self.assertIn("game database", self.problem_of(f.read()))

    def test_a_good_database_passes(self):
        with tempfile_folder() as tmp:
            self.database(os.path.join(tmp, "good.db3")).close()
            with open(os.path.join(tmp, "good.db3"), "rb") as f:
                self.assertIsNone(self.problem_of(f.read()))

    def test_an_archive_whose_bytes_changed_after_it_was_made_is_refused(self):
        # Read to its end before anything changes: its gzip check (a byte of it changed, or its second half gone) says the
        # archive is not the one that was made, which tar alone, stopping at its own end, never read (CLI-90; before, it
        # restored a changed one). The same archive as it was made passes.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"the backup's database " * 300})
            path = os.path.join(sb.data, "backups", name)
            with open(path, "rb") as f:
                good = f.read()
            for what, data in (("its check", good[:-8] + bytes([good[-8] ^ 0xFF]) + good[-7:]),
                               ("its second half gone", good[: len(good) // 2])):
                with open(path, "wb") as f:
                    f.write(data)
                self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1, what)
                self.assertIn(f"{name} cannot be restored: it changed or was cut short after it was made", sb.output(), what)
                self.assertEqual(sb.read("data/state/dmtq.db3"), b"current", what)
                self.assertEqual(sb.backups(), [name], what)
            with open(path, "wb") as f:
                f.write(good)
            self.assertIsNone(backup.changed_since_made(path))
            # A file that is no gzip stream at all is tar's to refuse, as before.
            with open(path, "wb") as f:
                f.write(b"not an archive")
            self.assertIsNone(backup.changed_since_made(path))

    def test_a_refused_archive_changes_nothing(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"not a database"})
            with mock.patch.object(backup, "database_problem", REAL_DATABASE_PROBLEM):
                self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1)
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"current")
            self.assertEqual(sb.backups(), [name])


class NetworkDatabaseTest(unittest.TestCase):
    """With DATABASE_URL naming a network database: the backup's database is the data layer's snapshot of it, and a
    restore loads the backup into it, both in the tools container (CLI-219)."""

    def test_a_backup_is_a_snapshot_of_the_network_database(self):
        with Sandbox(env_text="PUBLIC_HOST=192.168.0.10\nDATABASE_URL=mariadb://opendmtq@192.168.1.20/opendmtq\n") as sb:

            def snapshot(args):
                # The data layer's snapshot: a SQLite file at the schema's version where the step was told.
                made(os.path.join(sb.data, args[1][len("/data/"):])).close()
                return {"ok": True, "rows": {"Member": 0}}

            sb.steps["snapshot"] = snapshot
            path = backup.create("manual")
            self.assertIsNotNone(path)
            asked = sb.db_steps[-1]
            self.assertEqual(asked["step"], "snapshot")
            self.assertEqual(asked["args"][0]["DATABASE_URL"], "mariadb://opendmtq@192.168.1.20/opendmtq")
            self.assertTrue(asked["args"][1].startswith("/data/backups/.backup-"))
            with tarfile.open(path) as tar:
                self.assertIn("dmtq.db3", tar.getnames())
            # The step's own file gone: the archive alone is left.
            self.assertEqual(sb.backups(), [os.path.basename(path)])

    def test_a_snapshot_that_fails_is_said(self):
        with Sandbox(env_text="PUBLIC_HOST=192.168.0.10\nDATABASE_URL=mariadb://opendmtq@192.168.1.20/opendmtq\n") as sb:
            sb.steps["snapshot"] = lambda args: {"ok": False, "why": "refused", "detail": "x"}
            with self.assertRaises(SystemExit):
                backup.create("manual")
            self.assertIn("database backup failed: nothing answers at that address", sb.output())
            self.assertEqual(sb.backups(), [])

    def test_the_database_a_backup_or_a_restore_cannot_reach_is_named(self):
        # CLI-235: the step's refusal carries the database's description (as the real step gives it, run here on the
        # data layer), and the words name it: the name not found, nothing answering at its address (before, it said "the name
        # is not found", the name left out, for a backup of the bundled database the stack had taken down).
        answer = db.step_snapshot({"DATABASE_URL": "mariadb://opendmtq@no-such-name.invalid:3306/opendmtq",
                                   "DATABASE_PASSWORD": "x"}, "/nonexistent/snap.db3")
        self.assertFalse(answer["ok"])
        self.assertEqual((answer["host"], answer["port"]), ("no-such-name.invalid", 3306))
        with Sandbox(env_text="PUBLIC_HOST=192.168.0.10\nDATABASE_URL=mariadb://opendmtq@mariadb:3306/opendmtq\n") as sb:
            sb.steps["snapshot"] = lambda args: dict(answer, why="name", host="mariadb")
            with self.assertRaises(SystemExit):
                backup.create("manual")
            self.assertIn("database backup failed: the name mariadb is not found", sb.output())
            sb.steps["snapshot"] = lambda args: dict(answer, why="refused", host="192.168.1.20", port=3306)
            with self.assertRaises(SystemExit):
                backup.create("manual")
            self.assertIn("database backup failed: nothing answers at 192.168.1.20:3306", sb.output())

    def test_a_restore_loads_the_backup_into_the_network_database(self):
        with Sandbox(env_text="PUBLIC_HOST=192.168.0.10\nDATABASE_URL=postgres://opendmtq@192.168.1.20/opendmtq\n") as sb:
            sb.steps["snapshot"] = lambda args: (made(os.path.join(sb.data, args[1][len("/data/"):])).close(),
                                                 {"ok": True, "rows": {}})[1]
            loaded = {}

            def restore_into(args):
                # What the data layer would load: the copy the runner prepared, at this release's schema.
                loaded["path"] = os.path.join(sb.data, args[1][len("/data/"):])
                loaded["version"] = RealDatabaseTest.rows_in(loaded["path"], "SELECT version FROM OdqSchema")
                return {"ok": True, "rows": {"Member": 2}, "known": {"accounts_left": 3}}

            sb.steps["restore-into"] = restore_into
            with tempfile_folder() as tmp:
                made(os.path.join(tmp, "old.db3"), release="0.11").close()
                with open(os.path.join(tmp, "old.db3"), "rb") as f:
                    name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": f.read()})
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertEqual(loaded["version"], [(sb.schema_version(),)])
            self.assertEqual(sb.db_steps[-1]["args"][1], "/data/state/.restoring.db3")
            self.assertIn("as this server keeps its own accounts and sign-in services: 3 accounts", sb.output())
            self.assertEqual(sb.db_steps[-1]["args"][0]["DATABASE_URL"], "postgres://opendmtq@192.168.1.20/opendmtq")
            # Nothing of the job beside the state folder's own; no SQLite file swapped in.
            self.assertEqual(os.listdir(os.path.join(sb.data, "state")), [])
            # A load the database refuses: said, nothing changed.
            sb.steps["restore-into"] = lambda args: {"ok": False, "why": "read_only", "detail": ""}
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1)
            self.assertIn(f"{name} could not be restored: it takes no writes (a replica); nothing changed", sb.output())


class PermissionTest(unittest.TestCase):
    def test_files_of_another_user_get_the_way_out_not_a_traceback(self):
        # data/ after a run with sudo, then ./opendmtq backup as a user.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            with mock.patch("os.chmod", side_effect=PermissionError(13, "Permission denied", "data/backups")), \
                    mock.patch("sys.stdout", io.TextIOWrapper(io.BytesIO())):
                with self.assertRaises(SystemExit) as stop:
                    app.main(["backup"])
            self.assertEqual(stop.exception.code, 1)
            self.assertIn("sudo chown", sb.err.getvalue())


class DamagedTest(unittest.TestCase):
    """CLI-345: the database's file gone bad, from what `up` says to the server as it was, by the command it names alone. Before, `up` gave
    SQLite's words, and `restore` ended in a Python error as it read the file it was to replace."""

    WAYS = runpy.run_path(os.path.join(REPO, "tools", "tests", "spoil.py"))
    GOOD = "opendmtq-server-backup-20261203-120000-daily.tar.gz"

    def server(self, sb, kind, backups=True):
        """A stopped server whose file went bad that way, and its backups: a good one, then one made of the damaged file as Docker Compose's
        command line did, and one cut short."""
        sb.write("data/content/mobile/patch.txt", "x")
        sb.write("data/state/dmtq.db3", game_database())
        if backups:
            sb.archive(f"data/backups/{self.GOOD}", {"dmtq.db3": game_database()})
            sb.archive("data/backups/opendmtq-server-backup-20261203-130000-stop.tar.gz", {"dmtq.db3": b"no database" * 900})
            sb.write("data/backups/opendmtq-server-backup-20261203-140000-stop.tar.gz", b"\x1f\x8b\x08\0")
        self.WAYS["spoil"](backup.DB, kind)
        # No server starts on a damaged file; on one that is empty or gone it makes its tables.
        sb.healthy = self.WAYS["KINDS"][kind] != "damaged"
        sb.state = "exited"
        # How the last start of the one that ended went, and its log.
        sb.programs[("docker", "inspect")] = done(0, "exited 1 false 0 2026-12-04T06:00:00.0Z\n")
        real = sb._compose

        def ends(*args, **kwargs):
            r = real(*args, **kwargs)
            if args[0] == "up" and "server" in args and not sb.healthy:
                sb.state = "exited"
            return r
        return mock.patch.object(app, "have_game_data", return_value=True), mock.patch.object(system, "compose", ends)

    def test_every_way_has_its_way_back(self):
        for kind, state in self.WAYS["KINDS"].items():
            # (The sandbox's own look at a backup takes a few bytes for a database.)
            with self.subTest(kind), Sandbox() as sb, mock.patch.object(backup, "database_problem", REAL_DATABASE_PROBLEM):
                game, ends = self.server(sb, kind)
                with game, ends:
                    status = sb.call(app.cmd_up)
                    command = f"./opendmtq restore {self.GOOD}"
                    self.assertIn(command, sb.output())
                    if state == "damaged":
                        self.assertEqual(status, 1)
                        self.assertRegex(sb.output(), r"error: the server does not start: the database is damaged \([^()\n]+\)\. "
                                                      r"The newest backup puts the data back: " + re.escape(command) + "\n")
                        # The others say so too, of the stopped server.
                        sb.state = "exited"
                        self.assertIn(command, checks.lost_database(None))
                        self.assertEqual(sb.call(app.cmd_backup), 1)
                        self.assertIn("no backup was made: the database is damaged", sb.output())
                    sb.state = "exited"
                    self.assertEqual(sb.call(app.cmd_restore, name=self.GOOD, with_key=False), 0, sb.output())
                    self.assertNotIn("Traceback", sb.output())
                    con = sqlite3.connect(backup.DB)
                    self.assertEqual(con.execute("SELECT COUNT(*) FROM Play").fetchone(), (0,))
                    con.close()
                    kept = [n for n in os.listdir(os.path.dirname(backup.DB)) if ".damaged-" in n]
                    self.assertEqual(len(kept), 1 if state == "damaged" else 0)
                    if kept:
                        self.assertIn(f"the damaged database is kept as data/state/{kept[0]}", sb.output())
                    sb.healthy = True
                    self.assertEqual(sb.call(app.cmd_up), 0, sb.output())
                    self.assertIsNone(checks.lost_database(None))

    def test_without_a_backup_the_way_on_is_a_new_one(self):
        with Sandbox() as sb:
            game, ends = self.server(sb, "text", backups=False)
            with game, ends:
                self.assertEqual(sb.call(app.cmd_up), 1)
            self.assertIn("No backup of this server's is here to put back; ./opendmtq delete-data database --no-backup puts a new, empty database in its "
                          "place and keeps the damaged one beside it", sb.output())

    def test_one_it_cannot_read_is_not_replaced(self):
        for state, why in (("denied", ""), ("unknown", "database is locked")):
            with self.subTest(state), Sandbox() as sb:
                self.server(sb, "start")
                before = sb.read("data/state/dmtq.db3")
                sb.tools["repair"] = lambda args, env, state=state, why=why: done(0, json.dumps([state, why]) + "\n")
                with mock.patch.object(system, "data_owner_problem", return_value=None):
                    self.assertEqual(sb.call(app.cmd_restore, name=self.GOOD, with_key=False), 1)
                self.assertIn(f"the database in place cannot be read ({why or 'no right to'}); nothing changed", sb.output())
                self.assertEqual(sb.read("data/state/dmtq.db3"), before)

    def test_a_running_server_whose_copy_fails_says_why(self):
        # CLI-351: SQLite's online copy says of a full disk that nothing went wrong.
        for words, free, said in (("not an error", 40 * 1024, "no backup was made: the disk is full"),
                                  ("database disk image is malformed", 40 * 1024 ** 3, "no backup was made: the database is damaged"),
                                  ("database is locked", 40 * 1024 ** 3, "no backup was made: database is locked")):
            with self.subTest(words), Sandbox() as sb:
                self.server(sb, "middle" if "malformed" in words else "empty")
                if "malformed" not in words:
                    sb.write("data/state/dmtq.db3", game_database())
                sb.state = "running"
                sb.programs[("docker", "exec")] = lambda cmd, words=words, **k: done(1, "", words) if "php" in cmd else done()
                with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=free)):
                    self.assertEqual(sb.call(app.cmd_backup), 1)
                self.assertIn(said, sb.output())
                self.assertEqual([n for n in sb.backups() if "manual" in n], [])

    def test_a_restore_with_no_room_changes_nothing(self):
        # CLI-351: the copy beside the database does not fit, or cannot be brought to this release's tables there.
        for step, words in (("cp /in/dmtq.db3", "cp: error writing '/data/state/.restoring.db3': No space left on device"),
                            ("--snapshot", "opendmtq: cannot prepare the database: the disk is full"),
                            ("/in/keep_tokens.py", "sqlite3.OperationalError: database or disk is full")):
            with self.subTest(step), Sandbox() as sb:
                self.server(sb, "gone")
                sb.write("data/state/dmtq.db3", game_database() + b"")
                before, real = sb.read("data/state/dmtq.db3"), sb._compose

                def compose(*args, step=step, words=words, **kwargs):
                    return done(1, "", words + "\n") if any(step in str(a) for a in args) else real(*args, **kwargs)
                with mock.patch.object(system, "compose", compose):
                    self.assertEqual(sb.call(app.cmd_restore, name=self.GOOD, with_key=False), 1)
                self.assertRegex(sb.output(), r"error: opendmtq-server-backup-\S+ .*the disk is full\)?; nothing changed\n")
                self.assertEqual(sb.read("data/state/dmtq.db3"), before)


class RestoreTest(unittest.TestCase):
    def test_restoring_the_oldest_of_thirty_keeps_it(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            names = thirty(sb)
            self.assertEqual(sb.call(app.cmd_restore, name=names[0], with_key=False), 0, sb.output())
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"old 1")
            self.assertIn(names[0], sb.backups())

    def test_a_misspelt_name_changes_nothing(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            names = thirty(sb)
            self.assertEqual(sb.call(app.cmd_restore, name="opendmtq-2026O101-120000-manual.tar.gz", with_key=False), 1)
            # No safety copy was needed, so none pushed the oldest out.
            self.assertEqual(sb.backups(), sorted(names))
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"current")

    def test_on_a_fresh_clone(self):
        # Moving to a new machine: the archive was copied over and nothing has run yet.
        with Sandbox(env_text=None) as sb:
            name = sb.archive("moved/opendmtq-20260101-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"old key"})
            self.assertFalse(os.path.exists(sb.data))
            self.assertEqual(sb.call(app.cmd_restore, name=sb.path("moved/" + name), with_key=True), 0, sb.output())
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"old")
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"old key")
            # No base APK yet: the first build (setup) signs with the restored key.
            self.assertNotIn("builder", [t[0] for t in sb.tool_calls])
            self.assertIn("setup", sb.output())

    def test_a_restored_key_rebuilds_the_app_the_server_offers(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/apk/base/client.apk", b"apk")
            sb.write("data/apk/keystore/opendmtq.jks", b"key made by setup")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"old key"})
            sb.state = "running"
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=True), 0, sb.output())
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"old key")
            # The builder rebuilds because the key changed; it is not forced.
            self.assertIn(("builder", (), {}), sb.tool_calls)
            self.assertEqual(sb.state, "running")

    def test_the_key_alone_comes_back_and_nothing_else(self):
        # The signing key went missing (or another took its place) while the database went on: --key-only puts the
        # backup's key back and leaves the database, the songs and the settings as they are, the server running; the key
        # in place before it is kept beside it, and the app is built again with the restored key (CLI-241; before, the
        # only way back was a whole restore, which took the database back to the backup's day too).
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/apk/base/client.apk", b"apk")
            sb.write("data/apk/keystore/opendmtq.jks", b"key made since")
            sb.write("data/apk/keystore/password.txt", "made-since\n")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"old key", "keystore/password.txt": b"old\n"})
            before = sb.backups()
            sb.state = "running"
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False, key_only=True), 0, sb.output())
            # The key and its password, the backup's; the database as it was, and no backup of it needed.
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"old key")
            self.assertEqual(sb.read("data/apk/keystore/password.txt"), b"old\n")
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"current")
            self.assertEqual(sb.backups(), before)
            # The key before it, kept beside it, and said where.
            kept = [n for n in os.listdir(sb.path("data/apk")) if n.startswith("keystore-before-")]
            self.assertEqual(len(kept), 1, os.listdir(sb.path("data/apk")))
            self.assertEqual(sb.read(f"data/apk/{kept[0]}/opendmtq.jks"), b"key made since")
            self.assertIn(f"data/apk/{kept[0]}", sb.output())
            # Nothing stopped: the server keeps running; the builder makes the app again with the key.
            self.assertFalse([c for c in sb.compose_calls if c[:1] == ("stop",)], sb.compose_calls)
            self.assertEqual(sb.state, "running")
            self.assertIn(("builder", (), {}), sb.tool_calls)

    def test_the_key_alone_where_none_is_in_place(self):
        # The case the builder stops on: the key gone, the apps signed with it. Nothing to keep aside.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"old key"})
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False, key_only=True), 0, sb.output())
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"old key")
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"current")
            self.assertFalse([n for n in os.listdir(sb.path("data/apk")) if n.startswith("keystore-before-")])
            self.assertNotIn("kept in", sb.output())
            # Its password left in the folder without it: no key was kept, and none is said to be (DEP-371; before: "the key
            # before it is kept in ..." of a folder that held a password alone).
            os.remove(sb.path("data/apk/keystore/opendmtq.jks"))
            said = len(sb.output())
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False, key_only=True), 0, sb.output())
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"old key")
            self.assertNotIn("keystore-before-", sb.output()[said:])

    def test_the_key_alone_refuses_what_it_cannot_do_and_changes_nothing(self):
        # No key in the archive; the key in place already; asked together with --with-key: each said, nothing changed.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/apk/keystore/opendmtq.jks", b"the key")
            no_key = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"old"})
            same = sb.archive("data/backups/opendmtq-20260102-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"the key"})
            for name, words in ((no_key, "holds no signing key; nothing changed"),
                                (same, "is the one in place already; nothing changed")):
                with self.subTest(words=words):
                    self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False, key_only=True), 1)
                    self.assertIn(words, sb.output())
            self.assertEqual(sb.call(app.cmd_restore, name=same, with_key=True, key_only=True), 1)
            self.assertIn("--key-only and --with-key are two different restores", sb.output())
            self.assertEqual(sb.read("data/apk/keystore/opendmtq.jks"), b"the key")
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"current")
            self.assertFalse([n for n in os.listdir(sb.path("data/apk")) if n.startswith("keystore-before-")])
            self.assertNotIn("builder", [t[0] for t in sb.tool_calls])

    def test_a_failed_rebuild_is_reported(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/apk/base/client.apk", b"apk")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz",
                              {"dmtq.db3": b"old", "keystore/opendmtq.jks": b"old key"})
            sb.tools["builder"] = lambda args, extra: 1
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=True), 1)

    def test_a_server_that_does_not_come_back_is_reported(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"old"})
            sb.state = "running"
            with mock.patch.object(app, "wait_healthy", return_value=None):
                self.assertNotEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0)
            self.assertIn("logs", sb.output())


class RestoreSongsTest(unittest.TestCase):
    """A backup's added songs, hidden flags and ids go back as the admin pages' restore puts them back: through the tools
    container's songs.put_back, which copies them and makes their song list in one go under the songs' lock. The command
    line copies none of them itself, where an add or a hide on the admin pages (up through a restore) could come between."""

    def archive_with_songs(self, sb):
        """A backup with an added song, hidden flags and ids, whose files and folders only their owner may read (as one
        from another server may have them); returns its file name."""
        path = sb.path("data/backups/opendmtq-20260101-120000-manual.tar.gz")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            # The folders first, as an archive lists them, custom/ itself among them (create() always writes it).
            for folder in ("custom", "custom/songs", "custom/songs/1001"):
                info = tarfile.TarInfo(folder)
                info.type, info.mode = tarfile.DIRTYPE, 0o700
                tar.addfile(info)
            # Then the database and the songs' files.
            for name, data in (("dmtq.db3", b"old"), ("custom/songs/1001/song.json", b'{"song_id": 1001}'),
                               ("custom/hidden.json", b"[2]"), ("custom/ids.json", b'{"song": 1001}')):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o600
                tar.addfile(info, io.BytesIO(data))
        return os.path.basename(path)

    def test_the_songs_go_back_through_the_tools_container_and_are_not_copied_here(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            # Today's songs: another added song, another hidden one.
            sb.write("data/custom/songs/1002/song.json", '{"song_id": 1002}')
            sb.write("data/custom/hidden.json", "[5]")
            name = self.archive_with_songs(sb)
            seen = {}

            def put_back(args, extra_env):
                """The container's job, looked at when it starts: what it is asked, and what it finds at /in."""
                folder = os.path.join(extra_env["IMPORT_FROM"], "custom")
                seen["args"], seen["from"] = args, extra_env["IMPORT_FROM"]
                # The mode of everything it would read, the folder itself as ".".
                paths = [folder] + [os.path.join(d, n) for d, dirs, files in os.walk(folder) for n in dirs + files]
                seen["modes"] = {os.path.relpath(p, folder): stat.S_IMODE(os.stat(p).st_mode) for p in paths}
                # Today's flags as they were: nothing copied them before the job.
                seen["today"] = sb.read("data/custom/hidden.json")
                # The database is the backup's already: the songs follow it.
                seen["database"] = sb.read("data/state/dmtq.db3")
                # What the module prints when it put them back and made their list.
                return put_back_said()

            sb.tools["songs"] = put_back
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            # Nothing to say about the songs: they are back with their list.
            self.assertNotIn("song list", sb.output())
            # One job, in the container that sees all of data/ (the importer's has no data/custom), asked to put back the
            # archive's custom/ as /in shows it: the archive unpacked under data/, where Docker can mount it from.
            self.assertEqual([call for call in sb.tool_services if call[0] == "songs"], [("songs", "tools")])
            self.assertEqual(seen["args"], ("put-back", "/in/custom"))
            self.assertEqual(os.path.dirname(seen["from"]), sb.data)
            # Every folder and file readable by the container's user, whoever unpacked them.
            self.assertEqual(seen["modes"], {".": 0o755, "songs": 0o755, "songs/1001": 0o755, "songs/1001/song.json": 0o644,
                                             "hidden.json": 0o644, "ids.json": 0o644})
            self.assertEqual(seen["today"], b"[5]")
            self.assertEqual(seen["database"], b"old")
            # And still today's after the restore: here (with the container's job only looked at) nothing copied them.
            self.assertEqual(sb.read("data/custom/hidden.json"), b"[5]")
            self.assertTrue(os.path.isfile(sb.path("data/custom/songs/1002/song.json")))
            self.assertFalse(os.path.exists(sb.path("data/custom/songs/1001")))
            # The unpacked archive goes once the restore is done.
            self.assertFalse(os.path.exists(seen["from"]))

    def test_songs_that_could_not_go_back_stop_the_restore_and_say_how_to_try_again(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = self.archive_with_songs(sb)
            sb.state = "running"
            # put_back's copy failed in the container: it ends with 1 and its traceback.
            sb.tools["songs"] = lambda args, extra_env: done(1, "", "Traceback (most recent call last):\nshutil.Error: made up\n")
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1)
            # The traceback is shown, then what to do.
            self.assertIn("shutil.Error: made up", sb.output())
            self.assertIn(f"could not be put back (see above); its database is restored. Restore it again: ./opendmtq restore {name}",
                          sb.output())
            # The server is started again all the same, on the backup's database.
            self.assertEqual(sb.state, "running")
            self.assertEqual(sb.read("data/state/dmtq.db3"), b"old")

    def test_a_tools_image_from_before_put_back_does_not_pass_for_a_restore_of_the_songs(self):
        # An image older than the command line (built before an update that found no internet to build again, or named in
        # .env) knows no put-back: it ignores the words, makes today's song list, and ends with 0.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = self.archive_with_songs(sb)
            sb.tools["songs"] = lambda args, extra_env: done(0, '{"added": 1, "hidden": 1, "client_files": []}\n')
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 1)
            self.assertIn(f"the tools image is older than this command line and did not put the added songs in {name} back",
                          sb.output())
            self.assertIn(f"then restore again: ./opendmtq restore {name}", sb.output())
            # What the old module said, for whoever looks into it.
            self.assertIn('{"added": 1', sb.output())

    def test_a_song_list_that_could_not_be_made_is_said_and_the_restore_goes_through(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = self.archive_with_songs(sb)
            sb.tools["songs"] = lambda args, extra_env: put_back_said(why_not="made up reason")
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertIn("the added songs are back, but their song list was not made anew (made up reason); ./opendmtq up makes it",
                          sb.output())

    def test_an_archive_outside_the_backups_folder_is_named_by_its_path_to_try_again(self):
        # A backup copied over from another PC and restored where it lies: `restore` finds it by its path alone.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            name = self.archive_with_songs(sb)
            moved = sb.path("moved/" + name)
            os.renames(os.path.join(sb.data, "backups", name), moved)
            sb.tools["songs"] = lambda args, extra_env: 1
            self.assertEqual(sb.call(app.cmd_restore, name=moved, with_key=False), 1)
            self.assertIn(f"Restore it again: ./opendmtq restore {moved}", sb.output())

    def test_a_backup_without_the_custom_folder_leaves_todays_songs_alone(self):
        # A backup of a version from before added songs: it says nothing about them, so today's stay.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", b"current")
            sb.write("data/custom/hidden.json", "[5]")
            name = sb.archive("data/backups/opendmtq-20260101-120000-manual.tar.gz", {"dmtq.db3": b"old"})
            self.assertEqual(sb.call(app.cmd_restore, name=name, with_key=False), 0, sb.output())
            self.assertNotIn("songs", [call[0] for call in sb.tool_calls])
            self.assertEqual(sb.read("data/custom/hidden.json"), b"[5]")


class DownTest(unittest.TestCase):
    def test_a_stop_leaves_the_database_in_one_file(self):
        # CLI-341: the containers are ended with the database open, so what was played last stays in dmtq.db3-wal, and dmtq.db3 alone
        # (moved away, copied) lacks it. down moves it into the file in a container of what the admin pages ran, whichever image
        # the folder names by now, before its backup. (Here that container is this PC's Python on the same file.)
        real = subprocess.run
        with Sandbox() as sb:
            sb.state = "running"
            killed_server(backup.DB)
            self.assertIn("dmtq.db3-wal", os.listdir(os.path.dirname(backup.DB)))
            runs = []

            def container(cmd, stdin=None, **kwargs):
                self.assertEqual([c for c in sb.compose_calls if c[0] in ("stop", "down")], [("stop", "server", "admin", "builder", "edge")])
                runs.append(cmd)
                # (compose.yaml has data/state as the admin pages' /data.)
                self.assertEqual(cmd[-1], "/data/dmtq.db3")
                return real([sys.executable, *cmd[cmd.index("-I"):-1], backup.DB], stdin=stdin, capture_output=True, text=True)

            sb.programs[("docker", "inspect", "-f", "{{.Image}} {{.Config.User}}")] = done(0, "sha256:1234 33:33\n")
            sb.programs[("docker", "run")] = container
            self.assertEqual(sb.call(app.cmd_down), 0, sb.output())
            self.assertEqual(os.listdir(os.path.dirname(backup.DB)), ["dmtq.db3"])
            # Nothing is said of changes left beside it: there are none.
            self.assertNotIn("newest changes", sb.output())
            con = sqlite3.connect(backup.DB)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM Play").fetchone()[0], 5)
            con.close()
            self.assertEqual((len(runs), len(sb.backups())), (1, 1))
            self.assertIn("--volumes-from opendmtq-admin --entrypoint python3 sha256:1234", " ".join(runs[0]).replace(system.project(), "opendmtq"))
            # Stopped already: nothing beside the file, no container for it.
            self.assertEqual(sb.call(app.cmd_down), 0, sb.output())
            self.assertEqual(len(runs), 1)

    def test_a_stop_that_went_well_says_nothing_of_the_log(self):
        # CLI-346: the file as the container runs it, by its own words and its status: a server that was killed with scores in its log, one
        # that closed its database, one whose database is only being read. Before, each said that the newest changes stay in the log.
        script = os.path.join(REPO, "cli", "opendmtq_cli", "one_file.py")

        def run(path):
            with open(script, "rb") as source:
                r = subprocess.run([sys.executable, "-I", "-", path], stdin=source, capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dmtq.db3")
            killed_server(path)
            self.assertIn("dmtq.db3-wal", os.listdir(tmp))
            self.assertEqual(run(path), (0, ""))
            self.assertEqual(os.listdir(tmp), ["dmtq.db3"])
            self.assertEqual(run(path), (0, ""))
            # Another program that has it open, with no write under way, keeps the log's files, whose changes are in the file.
            reader = sqlite3.connect(path)
            reader.execute("INSERT INTO Play VALUES (77)")
            reader.commit()
            self.assertEqual(run(path), (0, ""))
            reader.close()
            # What is wrong is said, with a status that says so.
            self.assertEqual(run(os.path.join(tmp, "none.db3")), (1, f"no database at {os.path.join(tmp, 'none.db3')}\n"))
            with open(path, "r+b") as f:
                f.write(b"x" * 100)
            with open(path + "-wal", "wb"):
                pass
            status, said = run(path)
            self.assertEqual(status, 1)
            self.assertIn("not a database", said)

    def test_a_log_that_cannot_be_moved_stops_no_stop(self):
        with Sandbox() as sb:
            sb.state = "running"
            killed_server(backup.DB)
            sb.programs[("docker", "inspect", "-f", "{{.Image}} {{.Config.User}}")] = done(0, "sha256:1234 33:33\n")
            sb.programs[("docker", "run")] = done(1, "", "database or disk is full\n")
            self.assertEqual(sb.call(app.cmd_down), 0, sb.output())
            self.assertIn("the newest changes stay in data/state/dmtq.db3-wal, beside the database: the disk is full", sb.output())
            self.assertIn(("down",), sb.compose_calls)
            self.assertIn("dmtq.db3-wal", os.listdir(os.path.dirname(backup.DB)))

    def test_stops_even_when_the_online_snapshot_fails(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            sb.state = "running"
            # The server's 64 MB /tmp is too small for a large database.
            sb.programs[("docker", "exec")] = done(1, "", "disk I/O error")
            sb.call(app.cmd_down)
            self.assertIn(("down",), sb.compose_calls)
            self.assertIsNone(sb.state)
            self.assertEqual(len(sb.backups()), 1, sb.output())

    def test_a_database_of_this_pcs_own_is_backed_up_before_it_goes(self):
        # CLI-234: with the data in the mariadb service of this PC's own (COMPOSE_PROFILES), down stops the parts that
        # write, backs the database up while its service still answers, then takes everything down (before, it took the
        # service down first, and the backup's snapshot found no database to read); a backup that fails still ends down.
        with Sandbox("PUBLIC_HOST=192.168.0.10\nCOMPOSE_PROFILES=mariadb\n"
                     "DATABASE_URL=mariadb://opendmtq@mariadb:3306/opendmtq\n") as sb:
            sb.state = "running"
            taken = []

            def snapshot(args):
                # The database's service is there while the snapshot reads it: nothing took the stack down yet.
                taken.append([c[0] for c in sb.compose_calls])
                with open(args[1].replace("/data/", sb.data + "/"), "wb") as f:
                    f.write(b"snapshot")
                return {"ok": True, "tables": 1}

            sb.steps["snapshot"] = snapshot
            self.assertEqual(sb.call(app.cmd_down), 0, sb.output())
            self.assertEqual(len(taken), 1)
            self.assertNotIn("down", taken[0])
            self.assertEqual(sb.compose_calls[0], ("stop", "server", "admin", "builder", "edge"))
            self.assertEqual(sb.compose_calls[-1], ("down",))
            self.assertEqual(len(sb.backups()), 1, sb.output())
            sb.steps["snapshot"] = lambda args: {"ok": False, "why": "refused", "detail": "nothing answers"}
            self.assertNotEqual(sb.call(app.cmd_down), 0)
            self.assertEqual(sb.compose_calls[-1], ("down",))
            self.assertIn("database backup failed", sb.output())

    def test_down_after_down_starts_the_database_of_this_pcs_own_for_its_backup(self):
        # CLI-260: after ./opendmtq down the mariadb service is gone; a second down (restart's first half) backs the
        # database up all the same: its service started and waited for first, then everything down again (before: "database
        # backup failed: the name mariadb is not found", and restart stopped there).
        with Sandbox("PUBLIC_HOST=192.168.0.10\nCOMPOSE_PROFILES=mariadb\n"
                     "DATABASE_URL=mariadb://opendmtq@mariadb:3306/opendmtq\n") as sb:
            sb.backing = None

            def snapshot(args):
                # The step reaches the database only while its service answers.
                if sb.backing != "healthy":
                    return {"ok": False, "why": "name", "detail": "the name mariadb is not found"}
                with open(args[1].replace("/data/", sb.data + "/"), "wb") as f:
                    f.write(b"snapshot")
                return {"ok": True, "tables": 1}

            sb.steps["snapshot"] = snapshot
            self.assertEqual(sb.call(app.cmd_down), 0, sb.output())
            self.assertEqual(len(sb.backups()), 1, sb.output())
            calls = sb.compose_calls
            self.assertLess(calls.index(("--profile", "mariadb", "up", "-d", "--wait", "mariadb")),
                            next(i for i, c in enumerate(calls) if "python3" in c))
            self.assertEqual(calls[-1], ("down",))
            self.assertIsNone(sb.backing)


if __name__ == "__main__":
    unittest.main()
