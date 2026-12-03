"""Backups: made by hand or every day, kept to a limit, downloaded, brought in and restored. Each form's work is a function
(create, upload, delete, restore_backup, set_auto) that the API calls as well (api.py).

A backup is the same archive from every database the server can use: dmtq.db3 is a SQLite snapshot of the
backup's tables at the schema's version, made by the data layer (data/move.py snapshot()), with the signing key and the
added songs. A restore brings an archive of any release to this one's schema with the server's own runner (setup-db.php
--snapshot), then puts it in place: on SQLite by the online backup into the live file, as before; on MySQL, MariaDB and
PostgreSQL by one transaction that every other writer waits for (move.restore_into). What a restore keeps of the live
server is the data layer's rules (move.read_kept, put_kept), and the record of changes, which no restore takes back."""

import contextlib
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
import urllib.parse
import zlib

from flask import flash, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import NotFound

from .. import metrics, server_data, shared, songs
from ..data import db as dbm
from ..data import move
from ..data import settings as db_settings
from ..signin import secrets as signin_secrets
from . import auth, core, insights, jobs, recordings, status, tokens, webhooks
from .core import DB_ERRORS, Refused, ago, app, BASE, changed, db, private_file, safe_name, t, tp, why

# Backups made here are kept up to this many, like the CLI's.
KEEP_BACKUPS = 30

# Added songs' music and video hardly compress: with more of them than this, a backup stores everything as it is (gzip
# level 0, still a .tar.gz every tool opens) instead of spending seconds on them while the page waits.
STORE_ONLY_FROM = 64 * 1024 * 1024

# The ones the server makes by itself each day: the latest few.
KEEP_AUTO_BACKUPS = 7


def backup_files():
    """The archives in the backups folder as (name, when made), newest first; none when it cannot be read."""
    try:
        return sorted(((n, os.path.getmtime(os.path.join(core.BACKUPS, n))) for n in os.listdir(core.BACKUPS) if n.endswith(".tar.gz")),
                      key=lambda b: b[1], reverse=True)
    except OSError:
        return []


# What a backup's name starts with: what it is, in the release's files' order and in lower case
# (opendmtq-server-backup-20261117-120000-manual.tar.gz). Those made before 0.11.0 start with "opendmtq-", and 0.11.0's
# first builds wrote "OpenDMTQ-Server-Backup-": all are this server's backups.
BACKUP_PREFIX = "opendmtq-server-backup-"


def made_backups(names):
    """The backups among names that this server made of its own data, oldest first by the time in their names, whichever
    way they are named: the ones the pruning keeps to KEEP_BACKUPS. Not one brought in by hand, nor another server's data
    kept before a move replaced it (server_data.own_backup): nothing would make either again, so each stays until it is
    deleted by hand."""
    made = [n for n in names if n.lower().startswith("opendmtq-") and n.endswith(".tar.gz") and server_data.own_backup(n)]
    return by_stamp(made)


def by_stamp(names):
    """Backups' names oldest first by the time in them (20261117-120000): the names from 0.11.0 on sort before the older
    ones letter by letter, so the whole name would put a new backup first in line to go."""
    return sorted(names, key=lambda n: (m.group(0) if (m := re.search(r"\d{8}-\d{6}", n)) else "", n))


def new_backup_path(reason):
    """A name no archive has yet: two in one second must not overwrite each other (a restore's safety copy, the
    very archive it is restoring)."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(core.BACKUPS, f"{BACKUP_PREFIX}{stamp}-{reason}.tar.gz")
    n = 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(core.BACKUPS, f"{BACKUP_PREFIX}{stamp}-{reason}-{n}.tar.gz")
    return path


# What a backup and a restore work on, in folders of their own beside the backups (on the disk that holds them, where the
# archive itself goes or comes from): never in this service's /tmp, a tmpfs in memory with Docker Compose (1.5 GB,
# compose.yaml) and an emptyDir with a limit in the Helm chart, which a database or the added songs may outgrow. Hidden,
# and no .tar.gz: never on the list. One a stopped service left is cleared at its next start (clear_partial_backups).
WORK_PREFIXES = (".backing-up-", ".restoring-")


def work_folder(prefix):
    """A folder of its own for a backup's or a restore's work, beside the backups (WORK_PREFIXES), removed with all in it
    when the work ends: a TemporaryDirectory there."""
    os.makedirs(core.BACKUPS, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=core.BACKUPS, prefix=prefix)


# How much of an archive is read at a time on the way to its end, where the gzip stream's check is.
READ_PIECE = 1024 * 1024

# Extraction as the tar module will do it by default from Python 3.14: plain files and folders within the folder only,
# without the modes no backup needs (Python 3.12 and later; the older ones extract as before, the members picked below).
EXTRACT = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}


class ChangedArchive(Exception):
    """A backup archive whose bytes changed, or that was cut short, after it was made: its gzip stream does not check
    out (its CRC-32 and length at its end, or a stream that ends early)."""


def restorable(member):
    """Whether a restore takes this member of an archive: the database, and the added songs (plain files and folders under
    custom/, with no part that leads out of it)."""
    if member.name == "dmtq.db3":
        return member.isfile()
    return (member.name == "custom" or member.name.startswith("custom/")) and ".." not in member.name \
        and (member.isfile() or member.isdir())


def tar_begins(raw):
    """Whether the gzip stream in raw (read from its start) begins with a tar's header: the file was an archive when it was
    made, whatever happened to it since."""
    try:
        with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
            head = stream.read(tarfile.BLOCKSIZE)
        tarfile.TarInfo.frombuf(head, tarfile.ENCODING, "surrogateescape")
        return True
    except (OSError, EOFError, zlib.error, tarfile.HeaderError):
        return False


def key_member(member):
    """Whether a restore of the signing key alone takes this member of an archive: a plain file right in keystore/ (the key
    and its password, as a backup writes them), with no part that leads out of it."""
    rest = member.name[len("keystore/"):] if member.name.startswith("keystore/") else ""
    return member.isfile() and bool(rest) and "/" not in rest and ".." not in rest


def read_whole(path, into=None, take=restorable):
    """Reads a backup archive from its first byte to its last, and returns whether it holds the database (dmtq.db3).
    The tar module alone stops at the tar's own end and never reads the gzip stream's check after it: with more than
    STORE_ONLY_FROM of added songs an archive is stored uncompressed, and a changed byte of the database went live. into:
    a folder the members take() picks are unpacked into on the way, in the same read (a restore's: the database and the
    added songs, restorable(); the key's alone: key_member()). Raises ChangedArchive for an archive whose check fails or
    that ends short, and tarfile.ReadError for a file that is no gzip stream of a tar at all."""
    has_db = False
    with open(path, "rb") as raw:
        # Every gzip stream starts with these two bytes: a file without them is no backup, not a changed one.
        if raw.read(2) != b"\x1f\x8b":
            raise tarfile.ReadError("not a gzip stream")
        raw.seek(0)
        # Whether it began as an archive: tar reads ten kilobytes at a time, and one cut short in its first ones fails
        # before tar sees a header at all.
        began = tar_begins(raw)
        raw.seek(0)
        not_tar = None
        try:
            with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
                try:
                    # In the order the members come, as a stream: nothing is read twice.
                    with tarfile.open(fileobj=stream, mode="r|") as tar:
                        for member in tar:
                            has_db = has_db or (member.name == "dmtq.db3" and member.isfile())
                            if into is not None and take(member):
                                tar.extract(member, into, **EXTRACT)
                except tarfile.ReadError as e:
                    # No tar in a whole gzip stream, or one whose header a changed byte broke: the stream's check says
                    # which, once it is read to its end below.
                    not_tar = e
                # What tar did not read: the padding after its end, and the gzip stream's own end with its check.
                while stream.read(READ_PIECE):
                    pass
        except (gzip.BadGzipFile, EOFError, zlib.error) as e:
            # A stream that began as an archive, or whose header a changed byte spoiled, is a backup changed or cut short
            # after it was made; one with no archive in it at all (a few stray bytes after the two that start every gzip
            # stream) is none.
            if began or not_tar is not None:
                raise ChangedArchive(str(e)) from e
            raise tarfile.ReadError(str(e)) from e
    if not_tar is not None:
        raise not_tar
    return has_db


def tool_database():
    """A handle on the server's database for a backup's or a restore's work, closed at the block's end: no time limit on
    one statement (a snapshot of a large database reads for a while), the schema this process renders with."""
    return contextlib.closing(dbm.connect(core.database_settings().for_tool(), "backup", timed=False, schema=core.schema()))


def snapshot(path):
    """The server's database as a backup's dmtq.db3 at path (move.snapshot: SQLite's online backup as before, or one
    consistent read of a network database). A copy that SQLite's own check finds damaged raises sqlite3.DatabaseError, as
    a damaged live file's copy did before: it never becomes a backup."""
    with tool_database() as con:
        try:
            move.snapshot(con, path)
        except move.MoveError as e:
            if e.why == "damaged":
                raise sqlite3.DatabaseError("database disk image is malformed") from e
            raise


def change_mark():
    """What tells whether the server's data changed since a backup: the schema's version, the rankings' change
    number, the newest change noted here, purchase made, play token handed out, player account and mail opened; a network
    database has no file whose time says it. None while the database cannot say."""
    try:
        with db() as con:
            return [con.value(sql) for sql in (
                "SELECT MAX(version) FROM OdqSchema", "SELECT SUM(n) FROM BoardStamp", "SELECT MAX(id) FROM AuditLog",
                "SELECT MAX(id) FROM PlayerPurchase", "SELECT MAX(at) FROM SignIn", "SELECT MAX(id) FROM Member",
                "SELECT MAX(changed_at) FROM PlayerState", "SELECT MAX(changed_at) FROM LiveSwitch",
                "SELECT MAX(opened_at) FROM PlayerMail")]
    except DB_ERRORS:
        return None


def make_backup(reason, protect=None):
    """Database (a snapshot of any backend) and signing key in one archive, like `opendmtq backup`. The pruning never
    removes protect (the archive a restore is reading). Each one made, or failed, in the figures."""
    try:
        name = _make_backup(reason, protect)
    except BaseException:
        metrics.backup_done("failed")
        raise
    metrics.backup_done("made")
    return name


def _make_backup(reason, protect=None):
    """make_backup()'s own work."""
    os.makedirs(core.BACKUPS, exist_ok=True)
    path = new_backup_path(reason)
    # Under another name until it is whole: a restart or a full disk must not leave half an archive that counts as the
    # newest backup, on the list with a Restore button.
    partial = path + ".part"
    # What the data was when it was read, for the daily backup's next look (auto_backup_due): read before the snapshot,
    # so that a change made while it is taken counts as one after it.
    mark = change_mark()
    # The database's snapshot beside the archive it goes into, not in /tmp (WORK_PREFIXES).
    with work_folder(WORK_PREFIXES[0]) as tmp:
        snap = os.path.join(tmp, "dmtq.db3")
        # A damaged database copies without a word. As a backup it would push a good one out, so it does not become one
        # (snapshot() checks the copy).
        snapshot(snap)
        try:
            level = 0 if insights.folder_size(os.path.join(songs.CUSTOM, "songs")) > STORE_ONLY_FROM else 6
            with private_file(partial) as out, tarfile.open(fileobj=out, mode="w:gz", compresslevel=level) as tar:
                tar.add(snap, arcname="dmtq.db3")
                if os.path.isdir(os.path.join(core.APK, "keystore")):
                    tar.add(os.path.join(core.APK, "keystore"), arcname="keystore")
                # Added songs and hidden flags: the database's records refer to their ids. The folder itself goes
                # in even when empty: it says that this server had none then, and a restore removes later ones.
                folder = tarfile.TarInfo("custom")
                folder.type, folder.mode, folder.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
                tar.addfile(folder)
                for name in ("songs", "hidden.json", "ids.json"):
                    item = os.path.join(songs.CUSTOM, name)
                    if os.path.exists(item):
                        tar.add(item, arcname=f"custom/{name}")
        except (OSError, tarfile.TarError):
            if os.path.exists(partial):
                os.remove(partial)
            raise
    os.replace(partial, path)
    # Whether it holds the signing key, known here: the Backups page need not read the archive for it.
    mark = key_mark(path)
    if mark is not None:
        _holds_key[mark] = os.path.isfile(os.path.join(core.APK, "keystore", "opendmtq.jks"))
    # The data as this newest backup has it: the daily backup's next look compares with it (every replica reads it).
    if mark is not None:
        try:
            with db() as con:
                shared.put_value(con, "backup_mark", {"mark": mark, "at": int(time.time()), "name": os.path.basename(path)})
        except DB_ERRORS:
            pass
    # The disk's picture on the status page counts again.
    status._disk_cache.clear()
    # One brought here by hand stays until it is deleted by hand: nothing else would make it again.
    files = made_backups(os.listdir(core.BACKUPS))
    for old in files[:-KEEP_BACKUPS]:
        if old != protect:
            os.remove(os.path.join(core.BACKUPS, old))
    return os.path.basename(path)


def database_is_damaged():
    """True when the live SQLite file cannot be read as a database at all. A lock or a busy disk is not damage, and a
    network database is never damaged in this sense (its server keeps it whole, or answers nothing)."""
    s = core.database_settings()
    if s.dialect != "sqlite":
        return False
    try:
        con = sqlite3.connect(s.path, timeout=5)
        try:
            # odq:sqlite: SQLite's own quick check of its own file.
            return con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
        finally:
            con.close()
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        return True


def set_damaged_aside():
    """The damaged SQLite database out of the way but kept: the only way back there is. Its log and journal go with it,
    since SQLite would otherwise apply them to the restored file. The kept file's name."""
    path = core.database_settings().path
    kept = f"{os.path.basename(path)}.damaged-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    os.replace(path, os.path.join(os.path.dirname(path), kept))
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, os.path.join(os.path.dirname(path), kept + suffix))
    return kept


# The columns of the game's two tables that every release's database has had, which the pages read (PLAYER_ROWS, the plays'
# list).
GAME_COLUMNS = {"Member": {"id", "nickname", "guid", "udid"},
                "Play": {"pattern_id", "user_id", "score", "grade", "isAllCombo", "isPerfectPlay", "judgement"}}


def check_restorable(path):
    """Refuses a database that would break the server: read and brought to this release's schema as a copy, by the
    server's own runner (setup-db.php --snapshot: the upgrade every old SQLite database takes at the server's start),
    then the same statements as the live one will see and what the pages read, before anything of the live one changes.
    Raises ValueError with the page's words."""
    # SQLite's own checks of a SQLite file (a backup's database is always one).
    with contextlib.closing(sqlite3.connect(path)) as con:
        # odq:sqlite: a backup's database is a SQLite file, checked as one.
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(tp("bak.damaged"))
        # odq:sqlite: its tables, as the file lists them.
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        # odq:sqlite: the game's two tables' columns, as the file has them before the runner adds anything.
        columns = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t in GAME_COLUMNS if t in tables}
    if not {"Member", "Play"} <= tables:
        raise ValueError(tp("bak.not_game"))
    # The game's tables over other columns are no game's database: the runner would only add the missing columns to
    # them, and the players' rows would be gone (every release has had these, and the game reads its data with them).
    if any(not need <= columns[t] for t, need in GAME_COLUMNS.items()):
        raise ValueError(tp("bak.not_game"))
    code, said = core.setup_db("--snapshot", path)
    if code is None:
        # No runner here (PHP's command line or the program missing): the install is not whole; its log says what.
        app.logger.warning("restore: the backup's database cannot be prepared: %s", said)
        raise ValueError(tp("err.see_log"))
    if code != 0:
        # The runner's own words in the log; a newer release's database or one it cannot upgrade is no game's to restore.
        app.logger.warning("restore: setup-db.php --snapshot: %s", said)
        raise ValueError(tp("bak.not_game"))
    with contextlib.closing(sqlite3.connect(path)) as con:
        try:
            con.execute(f"SELECT COUNT(*) FROM ({core.PLAYER_ROWS}) AS p", (core.CHECK_UDID,)).fetchone()
            con.execute("SELECT pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement FROM Play LIMIT 1").fetchone()
        except sqlite3.Error as e:
            raise ValueError(tp("bak.not_game")) from e


class RestoreLease:
    """One restore at a time, and no backup, repair or deletion of the data beside one, on every replica: this process's
    lock and the restore's lease in the database (Lease restore), renewed while it is held (a restore takes minutes). Taken
    and given back as a lock is (acquire, release, with), also from another thread than the one that took it (a page's job
    gives back what its request took). A database that cannot be asked (a damaged one being restored) leaves this
    process's lock alone, as before 0.12.0."""

    NAME, SECONDS, RENEW = "restore", 60, 20

    def __init__(self):
        self._here = threading.Lock()
        self._held = False
        self._stop = threading.Event()

    def _take(self):
        """The lease taken (True), held by another (False), or no database to ask (None)."""
        try:
            with db() as con:
                return shared.take_lease(con, self.NAME, self.SECONDS, note="restore")
        except DB_ERRORS:
            return None

    def acquire(self, blocking=True, timeout=-1):
        if not self._here.acquire(blocking, timeout):
            return False
        while True:
            got = self._take()
            if got is not False:
                self._held = bool(got)
                if self._held:
                    # Renewed while held: a restore of a large database outlasts one lease.
                    self._stop = threading.Event()
                    threading.Thread(target=self._renew, args=(self._stop,), name="restore-lease", daemon=True).start()
                return True
            if not blocking:
                self._here.release()
                return False
            # Another replica restores: a moment, then again.
            time.sleep(0.2)

    def _renew(self, stop):
        while not stop.wait(self.RENEW):
            self._take()

    def release(self):
        self._stop.set()
        if self._held:
            try:
                with db() as con:
                    shared.give_back(con, self.NAME)
            except DB_ERRORS:
                # Its time runs out by itself.
                pass
        self._held = False
        self._here.release()

    def locked(self):
        """True while a restore (or the like) runs here or on another replica."""
        if self._here.locked():
            return True
        try:
            with db() as con:
                return shared.lease_holder(con, self.NAME) is not None
        except DB_ERRORS:
            return False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


# One restore at a time: the page can be open in two tabs, and the service can have replicas.
_restoring = RestoreLease()


@contextlib.contextmanager
def restoring(wait=False):
    """_restoring held for a block: waited for (wait), or refused at once while a restore runs (Refused 409, the page's
    words)."""
    if not _restoring.acquire(blocking=wait):
        raise Refused(409, "busy", t("bak.busy"))
    try:
        yield
    finally:
        _restoring.release()


def key_digest_in(archive):
    """SHA-256 of the signing key a backup archive holds, or None."""
    try:
        with tarfile.open(archive) as tar:
            member = next((m for m in tar.getmembers() if m.name == "keystore/opendmtq.jks" and m.isfile()), None)
            return hashlib.sha256(tar.extractfile(member).read()).hexdigest() if member else None
    except (tarfile.TarError, OSError):
        return None


def current_key_digest():
    try:
        with open(os.path.join(core.APK, "keystore", "opendmtq.jks"), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


@app.route(BASE + "/backups/auto", methods=["POST"])
def backups_auto():
    """Turns the daily backup on or off."""
    on = set_auto(request.form.get("action") == "on")
    flash(t("bak.auto_on" if on else "bak.auto_off"), "ok")
    return redirect(url_for("backups_page"))


def set_auto(on):
    """Turns the daily backup on or off. Returns whether it is on now."""
    core.save_settings(auto_backup=on)
    changed("backups_auto:" + ("on" if core.settings()["auto_backup"] else "off"))
    return core.settings()["auto_backup"]


@app.route(BASE + "/backups", methods=["GET", "POST"])
def backups_page():
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "create":
                # A job: with gigabytes of added songs it takes a while, which the page then follows (jobs.answer).
                return jobs.answer(jobs.start_page_task("backup", made_now), "backups_page")
            if action == "upload":
                flash(t("bak.uploaded", name=upload(request.files.get("file"))), "ok")
        except Refused as e:
            flash(e.words, e.tone)
        return redirect(url_for("backups_page"))
    # A backup or a restore of this page's that took longer than its form waited: followed here until it ends, then what
    # it said, on the page without it.
    wanted = request.args.get("job", "")
    if wanted and jobs.nothing_to_follow(wanted):
        return redirect(url_for("backups_page"))
    files = listing()
    daily, next_due = dailies(files)
    # The daily backups kept, as their places: the newest on the right, the empty ones at the left.
    slots = [None] * (KEEP_AUTO_BACKUPS - len(daily)) + daily[::-1]
    next_at = datetime.datetime.fromtimestamp(next_due).strftime("%m-%d %H:%M") if next_due else ""
    return render_template("backups.html", files=files, auto=core.settings().get("auto_backup"), slots=slots, next_at=next_at,
                           others=len(files) - len(daily), job=wanted or None, job_kind=jobs._jobs[wanted]["kind"] if wanted else None,
                           # A key in place now, which a key restored from a backup sends to a folder of its own beside it:
                           # its question says so only then.
                           key_now=current_key_digest() is not None)


def made_now(say):
    """Back up now, as its job (jobs.start_page_task): what the page says of it, and whether it worked."""
    try:
        return [("ok", t("bak.created", when=made_words(create())))], True
    except Refused as e:
        return [(e.tone, e.words)], False


def listing():
    """The backups, newest first: name, size, when made (and how long ago, for the page), its kind (a key of the page's
    words), and whether it holds a signing key (holds_key: what its More offers to restore alone)."""
    files = []
    for name, made in backup_files():
        try:
            files.append({"name": name, "size": os.path.getsize(os.path.join(core.BACKUPS, name)), "made": made, "ago": ago(made),
                          "kind": backup_kind(name), "key": holds_key(name)})
        except OSError:
            # Deleted a moment ago.
            pass
    return files


# Whether each backup holds a signing key, by its file's name, size and time (a backup never changes once it is made):
# found once a process (holds_key), or noted where this process made the backup (_made_backup).
_holds_key = {}


def key_mark(path):
    """What tells one backup file from another for holds_key(): its name, size and time; None when it is gone."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (os.path.basename(path), st.st_size, st.st_mtime_ns)


def holds_key(name):
    """Whether the backup name holds a signing key (keystore/opendmtq.jks): the Backups page offers its key alone to
    restore only then. Read as far as its key: every release writes the database first, then the key's folder, then the
    added songs, so the read stops where the added songs begin (or at its key) and never reads them. Another server's
    data kept before a replace holds that database alone. A file that cannot be read holds none."""
    path = os.path.join(core.BACKUPS, name)
    mark = key_mark(path)
    if mark is None:
        return False
    if mark in _holds_key:
        return _holds_key[mark]
    found = False
    if server_data.OTHER_SERVER not in name:
        try:
            # In the order the members come, as a stream: nothing read twice, nothing after the key's place.
            with tarfile.open(path, mode="r|gz") as tar:
                for member in tar:
                    if member.name == "keystore/opendmtq.jks" and member.isfile():
                        found = True
                        break
                    if member.name == "custom" or member.name.startswith("custom/"):
                        break
        except (tarfile.TarError, OSError, EOFError, zlib.error):
            found = False
    _holds_key[mark] = found
    return found


def dailies(files):
    """The daily backups kept (newest first, as many as are kept), and when the next one comes, or None when it is due
    already: a day after the newest backup of this server's own data (an uploaded one and another server's do not
    count), at the first look after it (every half an hour), if the game's data changed meanwhile."""
    daily = [f for f in files if f["kind"] == "bak.kind_auto"][:KEEP_AUTO_BACKUPS]
    # Backups of this server's own data: an uploaded one, or another server's data kept before a move replaced it, backs
    # up nothing of this server's.
    made_here = [f["made"] for f in files if server_data.own_backup(f["name"])]
    due = max(made_here) + 86400 if made_here else None
    return daily, (due if due and due > time.time() else None)


def create():
    """Makes a backup now: its name. Refused while a restore runs (it would be a backup of something half put back), and
    when it cannot be made (a locked database, a full disk), with no half-made archive left behind."""
    if not _restoring.acquire(blocking=False):
        raise Refused(409, "busy", t("bak.busy"))
    try:
        name = make_backup("admin")
    except (sqlite3.Error, OSError, tarfile.TarError) as e:
        raise Refused(500, "backup_failed", t("bak.failed", detail=why(e)))
    finally:
        _restoring.release()
    changed("backups_page:create", name)
    return name


def upload(storage):
    """Brings in a backup archive (.tar.gz) from elsewhere: its name here. Only what could be restored joins the list; a
    closer look comes when it is restored."""
    if not storage or not storage.filename.endswith(".tar.gz"):
        raise Refused(400, "no_file", t("bak.choose"))
    path = new_backup_path("uploaded")
    name = os.path.basename(path)
    try:
        os.makedirs(core.BACKUPS, exist_ok=True)
        with private_file(path) as out:
            storage.save(out)
        # Read whole before it joins the list: one whose bytes changed on the way is refused here, not restored later.
        try:
            has_db = read_whole(path)
        except ChangedArchive:
            os.remove(path)
            raise Refused(422, "backup_changed", t("bak.not_whole"))
        except (tarfile.TarError, EOFError):
            has_db = False
        if not has_db:
            os.remove(path)
            raise Refused(422, "not_backup", t("bak.not_backup"))
    except OSError as e:
        # Half a file (a full disk) must not join the list as a backup.
        if os.path.exists(path):
            os.remove(path)
        raise Refused(500, "upload_failed", t("bak.upload_failed", detail=why(e)))
    changed("backups_page:upload", name)
    return name


def backup_kind(name):
    """How a backup came to be, from its file's name, as a key of the page's words."""
    if "-auto" in name:
        return "bak.kind_auto"
    if "-uploaded" in name:
        return "bak.kind_uploaded"
    # Another server's data, kept before a move replaced it with this server's: its own kind, before the changes of this
    # server's own that a backup is made before ("-before-delete" and the like).
    if server_data.OTHER_SERVER in name:
        return "bak.kind_other"
    if "-before-" in name:
        return "bak.kind_before"
    if "-deploy" in name or "-update" in name:
        return "bak.kind_deploy"
    return "bak.kind_hand"


@app.route(BASE + "/backups/<name>/download")
def backup_download(name):
    return send_file(safe_name(name, core.BACKUPS, ".tar.gz"), as_attachment=True)


@app.route(BASE + "/backups/<name>", methods=["POST"])
def backup_action(name):
    action = request.form.get("action")
    try:
        if action == "delete":
            # Named by its day, as its question named it: read before the file goes.
            when = made_words(name)
            delete(name)
            flash(t("bak.deleted", when=when), "ok")
        elif action == "restore":
            # A job, as through the API: a restore can take longer than a request may wait (jobs.answer).
            return jobs.answer(start_restore(name), "backups_page")
        elif action == "key":
            # The signing key alone: what it did, then the build it started, which the App page follows.
            said, _, _ = restore_key(name)
            for tone, words in said:
                flash(words, tone)
        else:
            # Any other button on a backup that is gone says so too; one that is there changes nothing.
            backup_path(name)
    except Refused as e:
        flash(e.words, e.tone)
    return redirect(url_for("backups_page"))


def start_restore(name):
    """Starts restoring a backup as a job, for the Backups page and the API alike: the job's id. It says what the page says
    of a restore (restore_backup), and notes the change by whoever asked for it. Refused: no such backup, or a restore
    running already."""
    path = backup_path(name)
    # One restore at a time: the lock is taken here and given back by the job when it ends.
    if not _restoring.acquire(blocking=False):
        raise Refused(409, "busy", t("bak.busy"))

    def work(say):
        # The lock is given back whatever happens.
        try:
            said, done = restore_backup(name, path)
        finally:
            _restoring.release()
        # The log of changes: only a restore that happened.
        if done:
            changed("backup_action:restore", name)
        return said, done

    try:
        return jobs.start_page_task("restore", work, backup=name)
    except Exception:
        # No job to give the lock back: given back here.
        _restoring.release()
        raise


def kept_key_folder(when=None):
    """Where the signing key in place goes when a backup's takes its place: a folder of its own beside it, named by the time
    (keystore-before-20261201-140500), as Docker Compose's ./opendmtq restore --key-only keeps it. Beside the key rather
    than in a backup: an archive with no database is one no restore takes, and the backups' pruning would push it out;
    here it is never pruned, and putting it back is one rename."""
    return os.path.join(core.APK, "keystore-before-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(when)))


def put_key(name, path):
    """Puts the signing key of the backup at path in place of this server's, and nothing else of it: the database, the added
    songs and the settings stay as they are. The way back for a server whose key went missing (the builder stops, as phones
    update only with the key their app was signed with), or that moved to a new PC with data of its own. The key in place, when
    there is one, goes to a folder of its own beside it (kept_key_folder), which is returned, None where there was none. Refused: a
    backup changed after it was made, one that holds no key or this server's key already, or a restore, a backup, a repair or a
    deletion running."""
    # Not while a backup reads the key folder, nor a restore or the data's work runs: one at a time, as they are.
    if not _restoring.acquire(blocking=False):
        raise Refused(409, "busy", t("bak.busy"))
    try:
        keystore = os.path.join(core.APK, "keystore")
        os.makedirs(core.APK, exist_ok=True)
        # Unpacked beside the key's folder, on its disk: the restored key takes its place in one rename.
        with tempfile.TemporaryDirectory(dir=core.APK, prefix=".restore-key-") as tmp:
            try:
                # Read to its end: an archive whose bytes changed after it was made is refused, as a restore refuses it.
                read_whole(path, into=tmp, take=key_member)
            except ChangedArchive:
                raise Refused(422, "backup_changed", t("bak.key_not_restored", detail=tp("bak.changed")))
            except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
                raise Refused(422, "not_backup", t("bak.key_not_restored", detail=why(e)))
            restored = os.path.join(tmp, "keystore")
            theirs = key_digest_of(os.path.join(restored, "opendmtq.jks"))
            if theirs is None:
                raise Refused(422, "no_key", t("bak.key_none", when=made_words(name)))
            if theirs == current_key_digest():
                raise Refused(409, "same_key", t("bak.key_same", when=made_words(name)))
            kept = None
            if os.path.isdir(keystore):
                # The key in place stays within reach: apps signed with it since update only with it. A folder whose key is
                # gone (the password of it left) is put aside too, but no key was kept.
                aside = kept_key_folder()
                kept = aside if current_key_digest() is not None else None
                os.replace(keystore, aside)
            os.replace(restored, keystore)
            # As private as the builder makes them: the key and its password are its user's alone.
            os.chmod(keystore, 0o700)
            for entry in os.listdir(keystore):
                os.chmod(os.path.join(keystore, entry), 0o600)
    finally:
        _restoring.release()
    changed("backup_action:key", name)
    return kept


def restore_key(name):
    """put_key() as the Backups page's Restore the signing key and its API twin, then the app built again with the restored key, as
    the App page builds it. Returns (what to say, [(tone, words)], the build's job id or None, the folder the key before it went to
    or None). Refused: no such backup, and put_key()'s."""
    kept = put_key(name, backup_path(name))
    said = [("ok", t("bak.key_restored", when=made_words(name)))]
    if kept:
        said.append(("ok", t("bak.key_kept", folder=os.path.basename(kept))))
    # The app on offer signed with the restored key: built again, as the App page builds it, or why not now.
    from . import apps
    try:
        job, _ = apps.start_build("")
        said.append(("ok", t("bak.key_building")))
    except Refused as e:
        job = None
        said.append(("ok", t("bak.key_build_later", why=core.plain(e.words) if e.words else e.sentence())))
    return said, job, kept


def key_digest_of(path):
    """SHA-256 of a signing key's file, or None when there is none."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def backup_path(name):
    """A backup's archive by its name. Refused: no such backup (deleted meanwhile, or a name that is none)."""
    try:
        return safe_name(name, core.BACKUPS, ".tar.gz")
    except NotFound:
        raise Refused(404, "backup_not_found", t("bak.gone"))


def made_words(name):
    """When a backup was made, as the Backups page lists it and its questions name it (its file's time), for the words
    after an action on it; its name where its file is not there."""
    try:
        made = os.path.getmtime(os.path.join(core.BACKUPS, os.path.basename(name)))
    except OSError:
        return os.path.basename(name)
    return datetime.datetime.fromtimestamp(made).strftime("%Y-%m-%d %H:%M")


def delete(name):
    """Deletes a backup."""
    os.remove(backup_path(name))
    changed("backup_action:delete", name)


# How many steps a swap takes to copy the restored database (at least a page a step): the first step takes the live
# database's write lock and the copy holds it to its end, so a small first step leaves the last look (swap_in's at_lock)
# all of it to come.
SWAP_STEPS = 256


def swap_in(restored, at_lock=None):
    """The restored database in the live SQLite file's place. SQLite's online backup copies it into the live one, so the
    server keeps running and sees the restored data on its next request. at_lock(read_live): what goes into the restored
    copy at the last moment, run once the copy holds the live database's write lock, which it keeps from its first step to
    its end: what the server writes meanwhile waits, so nothing written after that look is lost with the database it
    replaces. Its change to the copy starts the copy again from the first page, the lock still held. read_live(): a
    connection to the live database as it stands, for that look."""
    live_path = core.database_settings().path
    # How the live database can be read while the copy holds its lock (live_reader).
    with contextlib.closing(sqlite3.connect(live_path, timeout=10)) as look:
        # odq:sqlite: how the live file keeps its journal.
        wal = str(look.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
    # The copy in the live file's journal mode: the swap copies its header, which carries the mode, and the runner may have
    # left the copy in write-ahead mode; the live file keeps the one it had.
    with contextlib.closing(sqlite3.connect(restored, timeout=10)) as fix:
        # odq:sqlite: the copy's journal as the live file's (the copy is this restore's alone).
        fix.execute("PRAGMA journal_mode = " + ("WAL" if wal else "DELETE")).fetchone()
    src, dst = sqlite3.connect(restored), sqlite3.connect(live_path, timeout=10)
    try:
        if at_lock is None:
            with dst:
                src.backup(dst)
            return
        looked = []

        def step(status, remaining, total):
            # The first step that went through (a busy one waits and tries again): the lock is held from here on.
            if not looked and status == sqlite3.SQLITE_OK:
                looked.append(remaining)
                at_lock(lambda: live_reader(wal, live_path))

        # odq:sqlite: the restored file's pages, for the swap's steps.
        pages = src.execute("PRAGMA page_count").fetchone()[0]
        with dst:
            src.backup(dst, pages=max(1, pages // SWAP_STEPS), progress=step)
        if looked and looked[0] == 0:
            # The copy was whole at its first step (a database of a page), and its lock gone before the look: the copy
            # made again with what the look put in it. A game's database has more pages than one, and never comes here.
            with dst:
                src.backup(dst)
    finally:
        src.close()
        dst.close()


def live_reader(wal, path):
    """A connection that reads the live SQLite database at path while a swap holds its write lock (swap_in): in write-ahead
    mode an ordinary one, which reads what was last committed; in the rollback journal's mode the lock keeps every reader
    out, and one that takes no lock reads the file, which holds what was last committed (the swap's own pages wait in its
    memory until its end)."""
    if wal:
        con = sqlite3.connect(path, timeout=5)
    else:
        con = sqlite3.connect(f"file:{urllib.parse.quote(path)}?immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    con.text_factory = core.read_text
    return con


def layer_handle(path, raw=None):
    """A data layer handle on the SQLite file at path (a restored copy), or on raw, a sqlite3 connection the caller opened
    to it (the live file read under a swap's lock): what the data layer's keep rules (move.read_kept, put_kept) run on."""
    s = db_settings.DbSettings("sqlite", path=path)
    if raw is None:
        return dbm.connect(s, "restore", timed=False, schema=core.schema())
    handle = dbm.Database(s, "restore", False, core.schema())
    handle.raw = raw
    handle.server_version = sqlite3.sqlite_version
    handle.version = dbm.version_tuple(handle.server_version)
    return handle


# The record of changes is the live server's whatever a restore brings back (changes.log beside the database was never
# in a backup before 0.12.0): today's lines go into the restored data, the restore's own after them.
def read_changes(con):
    """Every line of the record of changes in con, oldest first, with their ids (none of a database that has no record:
    one being set aside as damaged)."""
    try:
        return [tuple(r) for r in con.execute("SELECT id, at, what, target, named, who, extra FROM AuditLog ORDER BY id").fetchall()]
    except DB_ERRORS:
        return []


def put_changes(con, rows):
    """con's record of changes made exactly rows (read_changes()), in the caller's transaction."""
    con.execute("DELETE FROM AuditLog")
    con.executemany("INSERT INTO AuditLog (id, at, what, target, named, who, extra) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def kept_of(live_path, read=None):
    """What a SQLite restore keeps of the live database (move.read_kept) and its record of changes: from read (a sqlite3
    connection to it the caller opened) or from the file. (kept, changes)."""
    live = layer_handle(live_path, read)
    try:
        return move.read_kept(live), read_changes(live)
    finally:
        if read is None:
            live.close()


def put_all_kept(copy, kept, changes):
    """The restored copy given what the live server keeps, in one transaction of the copy's (a SQLite file apart from the
    server: nobody else writes to it). What the owner has to know of it (move.put_kept())."""

    def work(tx):
        said = move.put_kept(tx, kept)
        put_changes(tx, changes)
        return said

    return copy.write("restore", work)


def kept_words(known):
    """What a restore says of the accounts and the sign-in services beside "restored" (known: move.put_kept()'s answer), with what
    there is to do: [(tone, words)], nothing where everything came and works."""
    said, left = [], []
    if known["accounts_left"]:
        left.append(tp("bak.left_accounts", n=known["accounts_left"]))
    left += [tp("bak.left_service", name=name) for name in known["providers_left"]]
    if left:
        said.append(("note", t("bak.left", what=", ".join(left))))
    said += [("note", t("bak.named", name=now)) for _, now in known["providers_named"]]
    # Nobody signs in through these until it is done.
    return said + [("bad", t("bak.password_again" if one["kind"] == "ldap" else "bak.secret_again", name=one["name"])) for one in known["secrets"]]


class NotRestored(Exception):
    """Why a backup was not put back, in the page's words."""


def put_back(name, path):
    """Puts an archive's database and added songs in place, for the Backups page (restore_backup) and a host install's command
    line (opendmtq_tools/restore.py). What came of it: {"saved": the backup of the state before it or None, "kept": the file a
    damaged database before it was kept as or None, "missing": whether there was none at all, "known": what became of today's
    accounts and sign-in services (move.put_kept)}. Raises NotRestored. The caller holds _restoring."""
    # Unpacked beside the backups, where the archive itself is (WORK_PREFIXES): the database and every added song may be
    # larger than this service's /tmp, and a restore failed there saying the disk was full.
    try:
        work = work_folder(WORK_PREFIXES[1])
    except OSError as e:
        raise NotRestored(t("bak.not_restored", detail=why(e)))
    with work as tmp:
        try:
            # The database and the added songs (if the backup has them), read to the archive's end: one whose bytes
            # changed after it was made is refused before anything of the live server changes.
            if not read_whole(path, into=tmp):
                raise ValueError(tp("bak.no_db"))
            restored = os.path.join(tmp, "dmtq.db3")
            check_restorable(restored)
        except ChangedArchive:
            raise NotRestored(t("bak.not_restored", detail=tp("bak.changed")))
        except ValueError as e:
            raise NotRestored(t("bak.not_restored", detail=str(e)))
        except sqlite3.DatabaseError:
            raise NotRestored(t("bak.not_restored", detail=tp("bak.damaged")))
        except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
            raise NotRestored(t("bak.not_restored", detail=why(e)))
        # The way back first. A live database too damaged to copy is the case a backup is for: kept as a file instead.
        saved = kept = None
        # A SQLite database that is not there at all (deleted, or gone with its folder): nothing of it to save or keep, and
        # the backup takes its place whole. The repair names this restore for it; a start would make a new, empty one.
        settings = core.database_settings()
        missing = settings.dialect == "sqlite" and not os.path.isfile(settings.path)
        if not missing:
            try:
                saved = make_backup("before-restore", protect=name)
            except (*DB_ERRORS, OSError, tarfile.TarError) as e:
                if not (isinstance(e, sqlite3.DatabaseError) and database_is_damaged()):
                    # Nothing has changed yet, and nothing changes without the way back.
                    raise NotRestored(t("bak.not_saved", detail=why(e)))
                kept = set_damaged_aside()
        try:
            if settings.dialect == "sqlite":
                if missing:
                    # Its folder too, where it went with it: the restored file is made there.
                    os.makedirs(os.path.dirname(settings.path), exist_ok=True)
                # Nothing to keep of a database set aside as damaged, or of none.
                known = swap_restored(restored, damaged=kept is not None or missing)
                if kept is not None or missing:
                    # The owner's sign-in to the site, which the damaged (or missing) database held: made again from
                    # .env, as at a start (owner.pass beside the database kept it before 0.12.0).
                    auth.owner_file_write()
            else:
                known = load_restored(restored)
        except (*DB_ERRORS, OSError, move.MoveError) as e:
            app.logger.exception("restore of %s failed", name)
            if missing:
                # Nothing was saved first, as there was nothing to save: why alone.
                raise NotRestored(t("bak.not_restored", detail=why(e)))
            raise NotRestored(t("bak.restore_failed", detail=why(e), saved=saved or kept))
        restored_custom = os.path.join(tmp, "custom")
        if os.path.isdir(restored_custom):
            # The added songs, hidden flags and ids, and the song list made for them, under the songs' lock in one go: an
            # add or a hide on the Songs page, or a start's rebuild, waits until both are done (songs.put_back).
            not_rebuilt = songs.put_back(restored_custom)
            if not_rebuilt:
                # Without client data there is nothing to merge them with yet; the database is back all the same.
                app.logger.warning("restore: songs not rebuilt: %s", not_rebuilt)
    # The data is back: the start's note of a database found gone has nothing more to say (the Status page's line).
    from . import status
    status.forget_lost_database()
    return {"saved": saved, "kept": kept, "missing": missing, "known": known}


def restore_backup(name, path):
    """put_back() as the page's Restore. Returns what to say of it, in the page's words, [(tone, words)], and whether it was
    restored: the caller notes the change (a page in its request, the API's job when it ends). The caller holds _restoring."""
    try:
        came = put_back(name, path)
    except NotRestored as e:
        return [("bad", str(e))], False
    # The backup by its day, as its question named it; the state saved before it is the newest backup on the list.
    when = made_words(name)
    said = [("ok", t("bak.restored_missing", when=when) if came["missing"] else
                   t("bak.restored_damaged", when=when, kept=came["kept"]) if came["kept"] else t("bak.restored", when=when)),
            *kept_words(came["known"])]
    # The signing key stays this server's. A backup from another server (a move to a new PC)
    # needs its key, or its players' phones cannot update.
    theirs = key_digest_in(path)
    if theirs and theirs != current_key_digest():
        # Where the key comes back from: Docker Compose's command line has restore --with-key; a host install and the
        # Windows bundle have no such command, so they are told of the key's folder in the archive instead.
        from . import setup
        said.append(("bad", t("bak.other_key_host" if setup.HOST_INSTALL else "bak.other_key", name=name)))
    return said, True


def this_process_private():
    """What this process knows of the tables a backup leaves out, for a damaged live database that tells nothing: the key
    it signs the session cookie with and the sign-ins it holds as valid (the owner's who is restoring among them), as the
    files apart from the database kept them before 0.12.0; and the key of the sign-in providers' secrets where this run read
    it, so that the providers of this server's own backup go on working with nothing typed again."""
    now = int(time.time())
    keys = {"admin_cookie": core.this_runs_key().hex(), "secrets": signin_secrets.this_runs_key()}
    return {"ServerKey": [{"name": name, "secret": secret, "made_at": now} for name, secret in keys.items() if secret],
            "AdminSession": auth.known_sessions()}


def swap_restored(restored, damaged=False):
    """A SQLite restore: the restored copy (brought to this release's schema) given what the live server keeps, then put
    in the live file's place by the online backup (swap_in), the keep rules run again at the swap's lock with what the
    live database holds by then. Who is shown live, the broadcasts' settings, the API's tokens, the sign-in providers, the
    site's accounts with who each is at a provider, the chats' webhooks, the game's sign-ins, the highest player number, the
    server's own state and secrets and sign-ins (move.read_kept's rules) and the record of changes stay today's: an old
    backup starts nobody broadcasting, brings back no token, provider or account deleted since nor an old password, sends
    nothing of its webhooks' queue again, and signs nobody out.
    A damaged live database set aside, or one with nothing of its own yet (a new server: a move by backup and restore),
    has nothing to keep (move.KEPT_NOTHING, or read_kept's empty: the backup's accounts, webhooks, API tokens, sign-in
    providers, game sign-ins and broadcast switches and settings then stay) but the copy's own state. Tokens and webhooks are
    made and changed under their locks, held from the first look to the swap's end: none comes or goes in between. Returns what
    the owner has to know of the kept (move.put_kept())."""
    live_path = core.database_settings().path
    with tokens.LOCK, webhooks.LOCK:
        copy = layer_handle(restored)
        try:
            if damaged:
                # The copy's own server state, and of a live server that cannot be read only what this process knows of
                # what a backup leaves out: the owner restoring it stays signed in.
                own = [r for r in move.table_rows(copy, "ServerState") if r["name"] not in move.BACKUP_STATE]
                kept, changes = dict(move.KEPT_NOTHING, state=own, private=this_process_private()), read_changes(copy)
            else:
                kept, changes = kept_of(live_path)
            # Into the copy while it is still apart from the server: the database that takes the live one's place has them
            # from its first moment.
            known = put_all_kept(copy, kept, changes)
        finally:
            copy.close()

        def last_look(read_live):
            """At the swap's lock, nothing more coming from the server meanwhile: the keep rules again with what the live
            database holds by then (a game signed in a moment ago, a password changed on MY PAGE, the highest player
            number handed out, a sign-in to these pages), so that nothing written after the first look is lost."""
            if damaged:
                return
            with contextlib.closing(read_live()) as live:
                fresh, fresh_changes = kept_of(live_path, live)
            with contextlib.closing(layer_handle(restored)) as last:
                put_all_kept(last, fresh, fresh_changes)

        swap_in(restored, at_lock=last_look)
    return known


def load_restored(restored):
    """A network database's restore (MySQL, MariaDB, PostgreSQL): the restored copy loaded in one transaction under the
    restore guard, every other writer waiting at its own (move.restore_into, the same keep rules), then the record of
    changes as it was before it (no restore takes it back). Returns what the owner has to know of the kept (move.put_kept())."""
    with tool_database() as con:
        changes = read_changes(con)
        _, known = move.restore_into(con, restored)

        def work(tx):
            # The lines noted while the restore ran (its own guard kept every writer out) are none: today's go back whole,
            # and the next line's id comes after theirs (PostgreSQL's identity; MySQL's follows by itself).
            put_changes(tx, changes)
            move.set_identities(tx, [move.schema_of(tx).table("AuditLog")])

        con.write("restore", work)
        return known


# A backup a day, by itself, while the owner has that on: only when something changed since the last one, and at most the
# latest few of these are kept. The worker looks every half an hour (opendmtq_tools/worker.py, one for the whole server
# by its lease; inside this service on one PC), from the moment it starts: nobody needs to open a page for it, as after
# the PC restarted by itself. Why its last look could not make one is in the server's database (ServerState
# auto_backup_failure), for the status page of any replica; empty once one works.
FAILURE = "auto_backup_failure"


def auto_failure():
    """Why the daily backup's last look could not make one, in the page's words of when it failed ("" for none, also while
    the database cannot say)."""
    try:
        with db() as con:
            return str(shared.value(con, FAILURE, "") or "")
    except DB_ERRORS:
        return ""


def note_failure(words):
    """The daily backup's last look's failure (words, or "" when it worked), for the status page."""
    try:
        with db() as con:
            if words:
                shared.put_value(con, FAILURE, str(words))
            else:
                shared.drop_value(con, FAILURE)
    except DB_ERRORS:
        pass


def auto_backup_due(now, newest, last_change):
    """Is a daily backup due: the newest is a day old or more (or there is none), and the database has changed since."""
    return newest is None or (now - newest >= 86400 and last_change > newest)


def changed_since_backup():
    """When a network database changed last as far as a backup can tell: now when its data is not as the
    newest backup made here read it (change_mark(), kept with that backup), else when that backup was made; None while the
    database cannot say."""
    now_mark = change_mark()
    if now_mark is None:
        return None
    try:
        with db() as con:
            kept = shared.value(con, "backup_mark")
    except DB_ERRORS:
        return None
    if not isinstance(kept, dict) or kept.get("mark") != now_mark:
        return time.time()
    return float(kept.get("at") or 0)


def auto_backup_once():
    """One look: make the backup if it is due. Quietly: the page shows the result in its list."""
    if not core.settings().get("auto_backup"):
        return None
    # The newest backup of this server's own data: an uploaded one and another server's (server_data.own_backup) are
    # none, and leave the day's backup due.
    made = [b for b in backup_files() if server_data.own_backup(b[0])]
    s = core.database_settings()
    if s.dialect == "sqlite":
        # The file's own time says when the database last changed, as before 0.12.0.
        try:
            last_change = max(os.path.getmtime(s.path + end) for end in ("", "-wal") if os.path.exists(s.path + end))
        except (OSError, ValueError):
            return None
    else:
        last_change = changed_since_backup()
        if last_change is None:
            return None
    if not auto_backup_due(time.time(), made[0][1] if made else None, last_change):
        return None
    # Not in the middle of a restore: that would be a backup of something half put back. The next look tries again.
    if not _restoring.acquire(blocking=False):
        return None
    try:
        name = make_backup("auto")
    finally:
        _restoring.release()
    autos = by_stamp(b[0] for b in backup_files() if b[0].endswith("-auto.tar.gz"))
    for old in autos[:-KEEP_AUTO_BACKUPS]:
        os.remove(os.path.join(core.BACKUPS, old))
    return name


def daily_look():
    """The worker's half-hourly look: auto_backup_once(), and what came of it for the status page. Never raises: the next
    look tries again."""
    try:
        auto_backup_once()
        note_failure("")
    except Exception as e:  # pylint: disable=broad-except
        # The next look tries again; the status page says so, and when the newest backup is getting old.
        words = why(e)
        note_failure(words)
        app.logger.warning("automatic backup: %s", words)


def clear_partial_backups():
    """What a stopped service left of an archive it was writing, or of a backup's or a restore's work beside the backups
    (WORK_PREFIXES). Only old ones: `opendmtq backup` writes .part files too, and another of this service's processes may
    be at work."""
    try:
        for name in os.listdir(core.BACKUPS):
            path = os.path.join(core.BACKUPS, name)
            if time.time() - os.path.getmtime(path) <= 3600:
                continue
            if name.endswith(".part"):
                os.remove(path)
            elif name.startswith(WORK_PREFIXES) and os.path.isdir(path):
                # A folder with what it unpacked: all of it.
                shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass
