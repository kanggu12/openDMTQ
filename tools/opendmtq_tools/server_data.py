"""The server's data, part by part: how much each part holds, a backup before any of it goes, and deleting the parts asked
for. The admin pages' Server page, the API and both command lines (./opendmtq delete-data, with Docker Compose and on a host
install) all do it here, so that a part means the same everywhere.

Everything here works while the server runs: the database keeps its tables and loses its rows (the game server and the
admin pages go on with it, empty), a recording still being made stays, and a log that a program has open is emptied rather
than removed (Windows does not let a file in use go). The paths come from the environment, as the admin service and the
tools have them (OPENDMTQ_DB and the rest); the database is the data layer's (DATABASE_URL, else the SQLite file
OPENDMTQ_DB names), on any backend.

    python -m opendmtq_tools.server_data sizes                  the parts as JSON: their bytes, and whether they can go here
    python -m opendmtq_tools.server_data delete PART... [--backup] [--keep NAME]
    python -m opendmtq_tools.server_data backup                 a backup now: its name, nothing where there is no database
"""

import argparse
import contextlib
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

from . import migrations
from .data import db as dbm
from .data import move
from .data import schema as db_schema
from .data import settings as db_settings
from .data import sqlite_file
from .data.db import DbError

# The parts, in the order the Server page lists them. The words for each are the pages' (data.<part> in strings.py).
PARTS = ("database", "recordings", "songs", "apps", "backups", "logs", "game")

# The database's tables a deletion keeps. "Players, scores and accounts" is a season started over: it takes the people and what
# they did, and leaves the server as its owner set it up.
KEPT_TABLES = (
    # What the owner set up in the game: what is locked and what opens it, the lines of quests (a quest of a day or a week goes on
    # by the calendar), what a play of a chart costs, the start values and each line's rule. How far anybody was goes
    # with the players.
    "PlayLock", "Quest", "ChartPrice", "GameSetting",
    # And around it: the chats that are told (what waits to be sent to them and what their loop knew of the players goes), the
    # broadcasts' settings with the recordings' limits, the API's tokens (the owner's own keys to these pages; the Accounts page
    # deletes them), and the sign-in providers (an owner who signs in through one is not left outside by a deletion). Whose
    # person each account is goes with the accounts.
    "Webhook", "LiveSetting", "ApiToken", "IdentityProvider",
    # What the running server works with, which lived in files beside the database before 0.12.0: its state and secrets, the
    # sign-ins to these pages and the site, the throttles with the sign-ins under way, the one-time links and values, the record
    # of changes (the logs' part empties it), the jobs and leases.
    "ServerState", "ServerKey", "AdminSession", "SignInTry", "SignInFlow", "OneTimeLink", "ShownOnce", "AuditLog", "Job", "Lease",
    "OdqLock",
    # The schema's versions (the database stays prepared), and the rankings' change number (the server's boards are worked out
    # again past it, as after a restore).
    "OdqSchema", "BoardStamp",
    # The highest player number ever handed out: emptied, the next new phone would take a deleted player's number, and the
    # recordings kept under that number would show under the newcomer's name.
    "MemberNumber")

# The mails that stay: those for new players that wait for them (the ready-made welcome among them), as whoever comes now is one, and those
# for everybody whose time is still to come. A mail the players there were have already, or one to some of them by name, goes with them,
# and so does what is over or taken back.
KEPT_MAILS = "withdrawn_at IS NULL AND (until_at IS NULL OR until_at > ?) AND (who = 'new' OR (who = 'all' AND show_at > ?))"


def database_settings(environ=None):
    """The server's database as this process reaches it: DATABASE_URL and the rest from the environment (as the PHP layer
    reads them), else the SQLite file OPENDMTQ_DB names."""
    return db_settings.from_environment(os.environ if environ is None else environ)


def database(environ=None):
    """A handle on the server's database for a with block, closed at its end: a tool's (no time limit on one statement);
    on SQLite an existing file only."""
    s = database_settings(environ).for_tool()
    return contextlib.closing(dbm.connect(s, "tools", timed=False))

# What a backup holds of the custom folder, as the admin pages' backups have it (admin/backups.py, make_backup).
BACKED_UP = ("songs", "hidden.json", "ids.json")

# What a backup's name starts with, as the admin pages' and the command line's backups are named (admin/backups.py
# BACKUP_PREFIX): what it is, then when it was made and why, all in lower case.
BACKUP_PREFIX = "opendmtq-server-backup-"

# What a backup's work folder beside the backups starts with, as the admin pages' own (admin/backups.py WORK_PREFIXES), which
# clear one that a stopped program left.
WORK_PREFIX = ".backing-up-"

# The part of a backup's name that says it holds another server's data: what a move to a database that held another
# OpenDMTQ server's data kept of it before this server's replaced it (admin/database_card.py backup_target, the command
# line's db move --replace). Nothing of this server's is in it.
OTHER_SERVER = "-before-replace"
# The parts of a backup's name that say it holds nothing of this server's data: one brought in by hand (uploaded, from
# elsewhere) and another server's (OTHER_SERVER).
NOT_OWN = ("-uploaded", OTHER_SERVER)


def own_backup(name):
    """Whether a backup's file name says it holds this server's own data: what the Status page's Backups tile, the daily
    backup's day and the repair's way back for a lost database look at; an uploaded one and another server's data
    (NOT_OWN) never stand for it."""
    return not any(part in name for part in NOT_OWN)


# How a backup came to be, by the part of its name that says so, the first that fits (by hand where none does: -manual, -admin,
# and what an older release wrote). The command line has the same for Docker Compose (cli/opendmtq_cli/backup.py).
BACKUP_KINDS = (("daily", ("-auto",)), ("uploaded", ("-uploaded",)), ("other", (OTHER_SERVER,)), ("change", ("-before-",)),
                ("update", ("-update", "-deploy")), ("stop", ("-stop",)))
# How many of each kind stay. Each kind is counted alone, so that thirty players reset in an evening leave the day's
# backups, the owner's own and the only way back to the release before where they are.
KEPT_DAILY = 7
KEPT_EACH = 30


def backup_kind(name):
    """How a backup came to be: daily, uploaded, other (another server's data), change (before a reset, a deletion or a
    restore), update (before an update), stop (as Docker Compose's server stopped) or hand."""
    return next((kind for kind, parts in BACKUP_KINDS if any(part in name for part in parts)), "hand")


def by_stamp(names):
    """Backups' names oldest first by the time in them (20261117-120000): the names from 0.11.0 on sort before the older
    ones letter by letter, so the whole name would put a new backup first in line to go."""
    return sorted(names, key=lambda n: (m.group(0) if (m := re.search(r"\d{8}-\d{6}", n)) else "", n))


def old_backups(names):
    """The backups among names that newer ones of their kind push out, oldest first. Not one brought in by hand, nor another
    server's data: nothing would make either again, so each stays until it is deleted by hand. The first one before the newest
    update stays whatever came after it: a start that fails and is tried again may have kept the tables half changed since."""
    kinds, gone = {}, []
    for name in by_stamp(n for n in names if n.lower().startswith("opendmtq-") and n.endswith(".tar.gz") and own_backup(n)):
        kinds.setdefault(backup_kind(name), []).append(name)
    for kind, files in kinds.items():
        old = files[:-(KEPT_DAILY if kind == "daily" else KEPT_EACH)]
        if kind == "update" and old:
            # The release each came from, as its name says it.
            release = [re.search(r"-(update(?:-from-\d+\.\d+\.\d+)?|deploy)", n).group(1) for n in files]
            old = [n for n in old if n != files[release.index(release[-1])]]
        gone += old
    return by_stamp(gone)


def remove_old_backups(folder, protect=()):
    """Takes away what old_backups() names in the backups' folder, but for protect (names: the one a restore is about to read)."""
    for name in old_backups(os.listdir(folder)):
        if name not in protect:
            _remove(os.path.join(folder, name))


class Layout:
    """Where each part lives, from the environment as the admin service and the tools see it: OPENDMTQ_DB (the database,
    with the server's state beside it), OPENDMTQ_APK, OPENDMTQ_BACKUPS, OPENDMTQ_CUSTOM, OPENDMTQ_LOGS and
    OPENDMTQ_CONTENT, each with the admin service's own default."""

    def __init__(self, environ=None):
        e = os.environ if environ is None else environ
        self.environ = e
        # The database file, and the folder of the server's state it is in (the recordings too).
        self.db = e.get("OPENDMTQ_DB", "/data/dmtq.db3")
        self.state = os.path.dirname(self.db)
        # The database the data layer reaches: a SQLite file (db), or a server's on the network (no file here).
        try:
            self.settings = database_settings(e)
        except db_settings.SettingsError:
            self.settings = db_settings.DbSettings("sqlite", path=self.db)
        self.network = self.settings.dialect != "sqlite"
        # The apps folder: the client (base/), the apps built (out/), the signing key (keystore/, never deleted here).
        self.apk = e.get("OPENDMTQ_APK", "/apk")
        self.backups = e.get("OPENDMTQ_BACKUPS", "/backups")
        # Songs added on the admin pages, and what is made from them.
        self.custom = e.get("OPENDMTQ_CUSTOM", "/custom")
        # The server's logs (Apache's, PHP's, and on a host install this program's own).
        self.logs = e.get("OPENDMTQ_LOGS", "/data/logs")
        # The client data and the song data the import brought in.
        self.content = e.get("OPENDMTQ_CONTENT", "/srv/content")

    def folders(self, part):
        """The folders (and files) a part is made of, as paths; some may not be there."""
        return {
            # A network database has no file here: its size is the server's (sizes()).
            "database": [] if self.network else [self.db + suffix for suffix in dbm.SQLITE_FILES],
            "recordings": [os.path.join(self.state, "live-rec")],
            "songs": [os.path.join(self.custom, "songs")],
            "apps": [os.path.join(self.apk, "out")],
            "backups": [self.backups],
            # The record of changes is the database's (AuditLog) since 0.12.0; changes.log stays for an older release's.
            "logs": [self.logs, os.path.join(self.state, "changes.log"), os.path.join(self.state, "changes.log.1")],
            "game": [self.content, os.path.join(self.apk, "base")],
        }[part]


def size_of(path, seen=None):
    """The bytes under a path (a file: its own), each file with more than one name counted once; 0 when it is not there."""
    seen = set() if seen is None else seen
    try:
        top = os.lstat(path)
    except OSError:
        return 0
    if not os.path.isdir(path):
        return top.st_size
    total = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                st = os.lstat(os.path.join(folder, name))
            except OSError:
                continue
            # A file linked from two places (a broadcast's piece in its stream and in its recording) counts once.
            if st.st_nlink > 1:
                if (st.st_dev, st.st_ino) in seen:
                    continue
                seen.add((st.st_dev, st.st_ino))
            total += st.st_size
    return total


def can_delete(layout, part):
    """Whether this process may delete the part where it runs: the folder it is in can be written (the admin service of a
    Docker Compose server reads the game's files only, and cannot delete them; its command line can)."""
    for path in layout.folders(part):
        # A path that is there, or else the folder that would hold it.
        where = path if os.path.isdir(path) else os.path.dirname(path)
        if os.path.exists(where) and not os.access(where, os.W_OK):
            return False
    return True


def sizes(layout):
    """Each part: {part: {"bytes": n, "can_delete": bool}}, in PARTS' order."""
    out = {}
    for part in PARTS:
        # One count of linked files per part: a recording's pieces may be the live view's too.
        seen = set()
        out[part] = {"bytes": sum(size_of(p, seen) for p in layout.folders(part)), "can_delete": can_delete(layout, part)}
    if layout.network:
        # A network database's size as its server says it (0 while it cannot be asked).
        try:
            with database(layout.environ) as con:
                out["database"]["bytes"] = int(con.size())
        except DbError:
            pass
    return out


def backup(layout, reason="before-delete"):
    """A backup as the admin pages make one (the database, the signing key, the songs added, their hidden flags and ids),
    in the backups folder; returns its file name, or None when there is no database to back up. For the host install's
    command line, which has no admin pages of its own to ask. The database's snapshot from any backend (move.snapshot)."""
    if not layout.network and sqlite_file.state(layout.db)[0] == "none":
        return None
    os.makedirs(layout.backups, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(layout.backups, f"{BACKUP_PREFIX}{stamp}-{reason}.tar.gz")
    n = 1
    # Two in one second must not overwrite each other.
    while os.path.exists(path):
        n += 1
        path = os.path.join(layout.backups, f"{BACKUP_PREFIX}{stamp}-{reason}-{n}.tar.gz")
    partial = path + ".part"
    # Beside the backups, on their disk: a container's /tmp may be smaller than the database.
    with tempfile.TemporaryDirectory(dir=layout.backups, prefix=WORK_PREFIX) as tmp:
        snap = os.path.join(tmp, "dmtq.db3")
        # The data layer's snapshot: SQLite's online backup, consistent while the server writes; a network database's one
        # consistent read.
        with database(layout.environ) as con:
            move.snapshot(con, snap)
        # Readable by its owner only: it holds the signing key.
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as f, tarfile.open(fileobj=f, mode="w:gz") as tar:
                tar.add(snap, arcname="dmtq.db3")
                keystore = os.path.join(layout.apk, "keystore")
                if os.path.isdir(keystore):
                    tar.add(keystore, arcname="keystore")
                # The custom folder itself even when empty: a restore then knows this server had no added songs.
                folder = tarfile.TarInfo("custom")
                folder.type, folder.mode, folder.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
                tar.addfile(folder)
                for name in BACKED_UP:
                    item = os.path.join(layout.custom, name)
                    if os.path.exists(item):
                        tar.add(item, arcname=f"custom/{name}")
        except BaseException:
            if os.path.exists(partial):
                os.remove(partial)
            raise
    # Under its own name only when whole: half an archive must never be listed as a backup.
    os.replace(partial, path)
    remove_old_backups(layout.backups, protect=(os.path.basename(path),))
    return os.path.basename(path)


def older_release(layout):
    """The release whose tables the server's SQLite file has where that is an older one than this ("0.12.0"; "" for one from before
    0.12.0, whose file does not say), None where a start changes no table: at this release's version or a newer one, no file,
    an empty or a damaged one, or a database server's."""
    if layout.network or not os.path.isfile(layout.db):
        return None
    try:
        with database(layout.environ) as con:
            version = con.schema_version()
            if version is None:
                return "" if con.table_exists("Member") else None
            if version >= db_schema.Schema.load().version:
                return None
            # "0.12.0: the whole schema ..." (schema.json's migrations).
            return str(con.value("SELECT name FROM OdqSchema WHERE version = ?", (version,)) or "").partition(":")[0].strip()
    except (DbError, sqlite3.Error, OSError, ValueError):
        return None


def before_update(layout):
    """Before a start brings the owner's one file to this release's tables: a backup of it as it is, named after the release it comes
    from, which that release restores. Its name, None where there is none to make, or made already (a start that failed and is
    tried again). On a database server an update only adds, and its own backups are its owner's."""
    release = older_release(layout)
    if release is None:
        return None
    reason = f"update-from-{release}" if release else "update"
    changed = max(os.path.getmtime(path) for path in layout.folders("database") if os.path.isfile(path))
    try:
        made = [one.path for one in os.scandir(layout.backups) if one.name.endswith(".tar.gz") and f"-{reason}" in one.name]
    except OSError:
        made = []
    if any(os.path.getmtime(path) >= changed for path in made):
        return None
    return backup(layout, reason)


def new_database(layout):
    """A new, empty SQLite file where there is none, as the server's first start makes it (without PHP here that start still does)."""
    command = migrations.command()
    if command:
        subprocess.run([*command, layout.db, "--migrate-only"], capture_output=True, env={**os.environ, "DATABASE_URL": ""})


def _empty_database(layout, say):
    """Every row of the database goes but those of KEPT_TABLES and the mails that are for whoever comes (KEPT_MAILS); its tables stay,
    so the game server and the admin pages go on with it as with a new server that is set up. All of it in one transaction (under
    the restore guard: every other writer waits for it); then, on SQLite, it is made small again. A damaged file, which nothing can
    be emptied in, is kept beside a new one."""
    if not layout.network:
        state, detail = sqlite_file.state(layout.db)
        if state == "none":
            say("database: none yet")
            return True
        if state == "damaged":
            say(f"database: damaged ({detail}), kept as {sqlite_file.set_aside(layout.db)} beside a new, empty one")
            new_database(layout)
            return True
    with database(layout.environ) as con:
        try:
            schema = db_schema.Schema.load()
            tables = [t.name for t in schema.tables_on(con.dialect)]
        except (OSError, ValueError):
            # No schema file here: the tables the database has. odq:sqlite (a tool without the schema runs on SQLite's file).
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        # Those that are there: an older release's file has the new ones from the server's next start.
        emptied = [t for t in tables if t not in KEPT_TABLES and con.table_exists(t)]

        def work(tx):
            # Before the players go: a server of before this count has it in them alone, and whoever comes next would have the
            # number of somebody who was here, which no mail and no quest for new players is for.
            highest = move.numbers_handed_out(tx)
            for table in emptied:
                if table == "Mail":
                    tx.execute(f"DELETE FROM {tx.q(table)} WHERE NOT ({KEPT_MAILS})", (int(time.time()), int(time.time())))
                elif table == "MailPicture":
                    # A mail's picture stays with its mail (after Mail here: in the schema's order).
                    tx.execute(f"DELETE FROM {tx.q(table)} WHERE mail_id NOT IN (SELECT id FROM Mail)")
                else:
                    tx.execute(f"DELETE FROM {tx.q(table)}")
            if con.table_exists("MemberNumber"):
                tx.execute("DELETE FROM MemberNumber")
                tx.execute("INSERT INTO MemberNumber (last) VALUES (?)", (highest,))

        # Either every table is empty afterwards or none was touched.
        con.write("restore", work)
        if con.dialect == "sqlite":
            try:
                # odq:sqlite: its pages given back to the disk. Not being able to (a long read elsewhere) loses nothing.
                con.raw.execute("VACUUM")
            except sqlite3.OperationalError:
                pass
    say(f"database: emptied ({len(emptied)} tables)")
    return True


def _remove(path):
    """A file or a folder gone; True when it is gone."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
        return True
    except OSError:
        return False


def _empty_file(path):
    """A file made empty in place: a log that a program has open keeps writing to it (it appends), and Windows lets an
    open file be emptied but not removed."""
    try:
        with open(path, "r+b") as f:
            f.truncate(0)
        return True
    except OSError:
        return False


def _delete_recordings(layout, say):
    """Every recording but one still being made (its phone still writes to it); the limits the owner set stay."""
    root = os.path.join(layout.state, "live-rec")
    gone = kept = 0
    for player in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        folder = os.path.join(root, player)
        # One folder per player, named by a number; limits.json and anything else of the owner's are no player.
        if not (player.isdigit() and os.path.isdir(folder)):
            continue
        for rec in sorted(os.listdir(folder)):
            path = os.path.join(folder, rec)
            if os.path.exists(os.path.join(path, ".open")):
                kept += 1
                continue
            gone += _remove(path)
        # The player's folder with their last recording.
        try:
            os.rmdir(folder)
        except OSError:
            pass
    say(f"recordings: {gone} deleted" + (f", {kept} still being made kept" if kept else ""))
    return True


def _delete_songs(layout, say, rebuild=True):
    """The songs added on the admin pages, with their tiles; the ids handed out stay (a new song never takes an old one's,
    to which old plays point). The song list is made again without them, when this process can make it."""
    folder = os.path.join(layout.custom, "songs")
    names = []
    for song in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        try:
            with open(os.path.join(folder, song, "song.json"), encoding="utf-8") as f:
                names.append(str(json.load(f).get("name", "")))
        except (OSError, ValueError, AttributeError):
            pass
    gone = _remove(folder)
    for name in names:
        # Its tile beside the list, made from its jacket.
        if name:
            _remove(os.path.join(layout.custom, "thumbs", name + ".jpg"))
    if not gone:
        say("songs: could not be deleted")
        return False
    say(f"songs: {len(names)} added songs deleted")
    if rebuild:
        try:
            # The game's song list without them, now: phones get it at their next start.
            from . import songs
            if songs.has_game_data():
                songs.rebuild()
        except Exception as e:  # noqa: BLE001 - the songs are gone either way; the next start makes the list
            say(f"songs: the song list is made again at the next start ({e.__class__.__name__})")
    return True


def _delete_apps(layout, say):
    """The apps built (and what was made with them: the QR code, the PC installer's copy). The signing key stays: the next
    app installs over the phones' old one. The next start builds the app again."""
    folder = os.path.join(layout.apk, "out")
    gone = 0
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        gone += _remove(os.path.join(folder, name))
    say(f"apps: {gone} files deleted")
    return True


def _delete_backups(layout, say, keep=()):
    """Every backup but those in keep (the one made just before, when one was)."""
    gone = 0
    for name in sorted(os.listdir(layout.backups)) if os.path.isdir(layout.backups) else []:
        if name in keep or not (name.endswith(".tar.gz") or name.endswith(".part")):
            continue
        gone += _remove(os.path.join(layout.backups, name))
    say(f"backups: {gone} deleted" + (f", {', '.join(keep)} kept" if keep else ""))
    return True


def _delete_logs(layout, say):
    """The logs emptied: the ones being written in place, their older copies (.1, .2) removed."""
    done = 0
    files = [os.path.join(layout.logs, n) for n in sorted(os.listdir(layout.logs))] if os.path.isdir(layout.logs) else []
    files += [os.path.join(layout.state, "changes.log"), os.path.join(layout.state, "changes.log.1")]
    for path in files:
        if not os.path.isfile(path):
            continue
        # An older copy goes; one a program writes to is emptied (and an older copy that cannot go is emptied too).
        old = path.rsplit(".", 1)[-1].isdigit()
        done += (old and _remove(path)) or _empty_file(path)
    # The record of changes, in the database since 0.12.0 (a database not there yet has none).
    if layout.network or os.path.isfile(layout.db):
        try:
            with database(layout.environ) as con:
                con.execute("DELETE FROM AuditLog")
            done += 1
        except DbError as e:
            say(f"logs: the record of changes stays ({e})")
    say(f"logs: {done} emptied")
    return True


def _delete_game(layout, say):
    """The client data, the song data and the client the import brought in: what is in their folders, the folders
    themselves stay for the next import."""
    gone = 0
    for folder in (layout.content, os.path.join(layout.apk, "base")):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            gone += _remove(os.path.join(folder, name))
    say(f"game files: {gone} deleted")
    return True


def delete(layout, parts, keep=(), say=print, rebuild=True):
    """Deletes the parts asked for, in PARTS' order; keep: backups' names that stay (the one made just before). Returns
    {part: True when it is done}. A part this process cannot delete here (can_delete) is left as it is, False."""
    unknown = [p for p in parts if p not in PARTS]
    if unknown:
        raise ValueError(f"no such part: {', '.join(unknown)}")
    done = {}
    for part in PARTS:
        if part not in parts:
            continue
        if not can_delete(layout, part):
            say(f"{part}: not here (read-only)")
            done[part] = False
            continue
        try:
            if part == "database":
                done[part] = _empty_database(layout, say)
            elif part == "recordings":
                done[part] = _delete_recordings(layout, say)
            elif part == "songs":
                done[part] = _delete_songs(layout, say, rebuild=rebuild)
            elif part == "apps":
                done[part] = _delete_apps(layout, say)
            elif part == "backups":
                done[part] = _delete_backups(layout, say, keep)
            elif part == "logs":
                done[part] = _delete_logs(layout, say)
            else:
                done[part] = _delete_game(layout, say)
        except (OSError, sqlite3.Error, DbError, move.MoveError) as e:
            say(f"{part}: {sqlite_file.words(e, os.path.dirname(layout.db))}")
            done[part] = False
    return done


def why_none(layout, error):
    """Why a backup could not be made, in words: a damaged database's with the way back, which a backup of it would not be."""
    from . import repair
    found = repair.damaged(layout)
    return repair.damaged_words(found) if found else sqlite_file.words(error, os.path.dirname(layout.db))


def main(argv=None):
    p = argparse.ArgumentParser(prog="server_data", description="The server's data, part by part.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sizes", help="each part's bytes, as JSON")
    d = sub.add_parser("delete", help="delete these parts")
    d.add_argument("parts", nargs="+", choices=PARTS)
    d.add_argument("--backup", action="store_true", help="make a backup first, and keep it")
    d.add_argument("--keep", action="append", default=[], help="a backup's file name that stays")
    sub.add_parser("backup", help="a backup now")
    sub.add_parser("before-update", help="a backup of an older release's SQLite file")
    args = p.parse_args(argv)
    layout = Layout()

    def made_one(make, *reason):
        """A backup's name, "" where there is none to make, None where it was not made: why is said, for whoever asked (a start goes on
        without it)."""
        try:
            return make(layout, *reason) or ""
        except (DbError, sqlite3.Error, move.MoveError, OSError, tarfile.TarError) as e:
            print("no backup was made: " + why_none(layout, e), file=sys.stderr)
            return None

    if args.cmd in ("backup", "before-update"):
        made = made_one(backup, "manual") if args.cmd == "backup" else made_one(before_update)
        if made:
            print(made)
        return 1 if made is None else 0
    if args.cmd == "sizes":
        print(json.dumps(sizes(layout)))
        return 0
    keep = list(args.keep)
    if args.backup:
        made = made_one(backup)
        if made is None:
            # Nothing is deleted that no backup holds.
            return 1
        if made:
            print(f"backup {made}", flush=True)
            keep.append(made)
    done = delete(layout, args.parts, keep=keep, say=lambda line: print(line, flush=True))
    return 0 if all(done.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
