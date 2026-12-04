"""Backups of everything that cannot be downloaded again: the database, the signing key, .env.

A backup is one .tar.gz in data/backups. The newest of each kind are kept (old_backups). Its database is always a SQLite file at the schema's
version, whichever database the server uses: SQLite's online backup as before, or on MySQL, MariaDB and
PostgreSQL the data layer's snapshot, made in the tools container. A restore brings any backup's database to this
release's schema by the migrations' runner (setup-db.php --snapshot, in the server's image) and then keeps what the live
server keeps (data/move.py's rules), on SQLite by swapping the file in, elsewhere by loading it into the database.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
import tempfile
import zlib

from . import db, ended, env, system
from .system import DATA, ENV_FILE

BACKUPS = os.path.join(DATA, "backups")
DB = os.path.join(DATA, "state", "dmtq.db3")
KEYSTORE = os.path.join(DATA, "apk", "keystore")
# The part of a backup's name that says it holds another server's data: what a move to a database that held another
# OpenDMTQ server's data kept of it before this server's replaced it (db.py backup_target, the admin pages' move; the
# tools' server_data.OTHER_SERVER). Nothing of this server's is in it.
OTHER_SERVER = "-before-replace"
# The parts of a backup's name that say it holds nothing of this server's data: one brought in by hand on the admin pages
# (uploaded, from elsewhere) and another server's (OTHER_SERVER).
NOT_OWN = ("-uploaded", OTHER_SERVER)
# How a backup came to be, by the part of its name that says so, and how many of each kind stay: the admin pages' rules (the tools'
# server_data.py: the two packages do not import each other, and a test keeps them the same).
KINDS = (("daily", ("-auto",)), ("uploaded", ("-uploaded",)), ("other", (OTHER_SERVER,)), ("change", ("-before-",)),
         ("update", ("-update", "-deploy")), ("stop", ("-stop",)))
KEPT_DAILY = 7
KEPT_EACH = 30
# Past this many bytes of added songs a backup is stored without compression (their music and video hardly shrink):
# the same limit as STORE_ONLY_FROM in tools/opendmtq_tools/admin.
STORE_ONLY_FROM = 64 * 1024 * 1024
# Where a restore makes the restored database ready, in the container, beside the live one: on the same disk, so that it
# takes the live one's place in one rename. The server's container sees data/state as /data: the same file there.
RESTORING = "/data/state/.restoring.db3"
RESTORING_IN_SERVER = "/data/.restoring.db3"
# The migrations' runner in the server's image.
SETUP_DB = "/opt/opendmtq/game/bin/setup-db.php"
# The note a start leaves beside the database when it found the file gone while the server had one and went on with a new,
# empty one (tools/opendmtq_tools/repair.py LOST_FILE: the two packages do not import each other): the admin pages' Status
# page says it while it is there; a restore that succeeds takes it away. Its name, beside the database (DB).
LOST_FILE = "database-lost.json"


def no_database():
    """True when there is no SQLite database: no file, or an empty one, which SQLite takes for a new database (a power cut may leave
    one; tools/opendmtq_tools/repair.py gone())."""
    try:
        return not os.path.isdir(DB) and os.path.getsize(DB) == 0
    except OSError as e:
        return isinstance(e, FileNotFoundError)


def database_gone():
    """The newest backup's name ("" for none) when the SQLite file is gone, or empty, while the server had one, as the repair decides
    it (repair.had_a_database): a backup of its own, the app's signing key or an app it built beside it. None while it is
    there, on a network database, and on a new server."""
    if network_database() or not no_database():
        return None
    # (delete-data's database empties its tables and keeps its file: a file that is gone was lost.)
    newest = newest_good() or ""
    if newest or newest_own() or os.path.isfile(os.path.join(KEYSTORE, "opendmtq.jks")) or os.path.isfile(
            os.path.join(DATA, "apk", "out", "latest.json")):
        return newest
    return None


def note_lost(backup):
    """The start goes on with a new, empty database in the place of one that is gone: noted for the admin pages, whole or
    not at all, the first note kept. The containers' user owns it, as the rest of data/state."""
    path = os.path.join(os.path.dirname(DB), LOST_FILE)
    if os.path.isfile(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, part = tempfile.mkstemp(prefix=".database-lost-", dir=os.path.dirname(path))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"at": int(time.time()), "backup": backup, "empty": True}, f)
    os.chmod(part, 0o644)
    if os.getuid() == 0:
        os.chown(part, *system.run_ids())
    os.replace(part, path)


def clear_lost():
    """The note taken away once a restore has put a backup's database in place."""
    try:
        os.remove(os.path.join(os.path.dirname(DB), LOST_FILE))
    except OSError:
        pass


def damage_of(path):
    """SQLite's words for what is wrong with the file at path, "" for a whole one and for one that only cannot be read now. Where
    nothing else uses the file: a copy, or a stopped server's (tools/opendmtq_tools/data/sqlite_file.py state())."""
    if os.path.isdir(path):
        return "a folder is in its place"
    try:
        con = sqlite3.connect(path)
        try:
            # odq:sqlite: SQLite's own check of its own file.
            return "" if con.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok" else "database disk image is malformed"
        finally:
            con.close()
    except sqlite3.Error as e:
        damaged = not isinstance(e, sqlite3.OperationalError) or "unsupported file format" in str(e)
        return str(e) if damaged else ""


def damaged_words(detail=None):
    """What there is to say of a damaged SQLite database, with the command that puts its data back; "" for one that is not (detail:
    what is wrong, where that is known: else a stopped server's file is looked at)."""
    if network_database() or detail is None and no_database():
        return ""
    detail = damage_of(DB) if detail is None else detail
    return db.damaged_words((detail, newest_good() or ""), "./opendmtq") if detail else ""


def file_state():
    """How the server's SQLite file is, as the server's own user sees it, whatever runs: (state, SQLite's words), of
    tools/opendmtq_tools/data/sqlite_file.py state(); ("ok", "") on a network database."""
    if network_database():
        return "ok", ""
    from .app import tools_env
    r = system.tool("repair", "file", container_env=tools_env(), capture=True)
    try:
        state, detail = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        system.die("the database in place could not be looked at: " + ((r.stderr or r.stdout).strip().splitlines() or ["no reason was given"])[-1])
    return state, detail


def network_database():
    """True when the server keeps its data in a network database (DATABASE_URL in .env or the environment, which only
    names MySQL, MariaDB or PostgreSQL here: the containers see one SQLite file, data/state/dmtq.db3)."""
    url = os.environ.get("DATABASE_URL") or env.load(ENV_FILE).get("DATABASE_URL") or ""
    return bool(url.strip()) and not url.strip().lower().startswith("sqlite")


def database_environ():
    """The data layer's environment for the server's database, as the tools container sees it (the command line's
    ComposePlace: passwords read here, data/ as /data)."""
    from .app import ComposePlace
    return ComposePlace().environ()


def _snapshot_network(dest):
    """A backup's database from the server's network database, by the data layer in the tools container: a SQLite file
    at the schema's version (one consistent read: writers go on meanwhile), written beside the backups, then moved to
    dest."""
    name = f".backup-{os.getpid()}.db3"
    here = os.path.join(BACKUPS, name)
    os.makedirs(BACKUPS, exist_ok=True)
    try:
        answer = db.Container(system.db_step).run("snapshot", database_environ(), f"/data/backups/{name}")
        if not answer.get("ok"):
            system.die("database backup failed: " + db.why_words(answer.get("why"), answer.get("detail", ""),
                                                                db.where_of(answer)))
        shutil.move(here, dest)
    finally:
        # Nothing of the step's own left beside the backups.
        for suffix in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(here + suffix):
                os.remove(here + suffix)


def _snapshot_db(dest):
    """Consistent copy of the database into dest, even while the server writes to it."""
    if system.container_state() == "running":
        # SQLite's online backup, run by the server's own PHP inside the container. The copy goes
        # next to the database (data/state), not into the container's 64 MB /tmp, which a large
        # database does not fit.
        snap = "/data/.opendmtq-backup.db3"
        r = subprocess.run(["docker", "exec", system.container(), "php", "-r",
                            'try { $s = new SQLite3("/data/dmtq.db3", SQLITE3_OPEN_READONLY); $s->busyTimeout(5000); $d = new SQLite3($argv[1]);'
                            # backup() only warns when it fails, and an empty file would pass as the backup. Why is the copy's to say.
                            'if (!@$s->backup($d)) { fwrite(STDERR, $d->lastErrorMsg()); exit(1); } $d->close();'
                            '} catch (Exception $e) { fwrite(STDERR, $e->getMessage()); exit(1); }', snap],
                           capture_output=True, text=True)
        if r.returncode != 0:
            subprocess.run(["docker", "exec", system.container(), "rm", "-f", snap], capture_output=True)
            state, detail = file_state()
            if state == "damaged":
                system.die(f"no backup was made: {damaged_words(detail)}")
            system.die(f"no backup was made: {ended.words(r.stderr.strip() or r.stdout.strip(), os.path.dirname(DB))}")
        # Stream it out (whoever owns data/state), then remove the copy.
        with open(dest, "wb") as out:
            subprocess.run(["docker", "exec", system.container(), "cat", snap], stdout=out, check=True)
        subprocess.run(["docker", "exec", system.container(), "rm", "-f", snap], capture_output=True)
    else:
        _copy_stopped_db(dest)


def _copy_stopped_db(dest):
    """Copy of a database nothing is writing to. The file alone may not be all of it: a server that
    stopped leaves recent commits in dmtq.db3-wal (write-ahead mode, see server/game/bin/setup-db.php), and one
    that crashed in the middle of a commit leaves the way back in dmtq.db3-journal. So the copy gets
    those files too, and SQLite makes it whole, in the copy's own folder, touching nothing of the
    original."""
    shutil.copyfile(DB, dest)
    sides = [end for end in ("-wal", "-journal") if os.path.isfile(DB + end)]
    for end in sides:
        shutil.copyfile(DB + end, dest + end)
    if not sides:
        return
    try:
        con = sqlite3.connect(dest)
        try:
            # A first read applies a journal; the checkpoint moves the log into the file. odq:sqlite: the copy of a
            # SQLite file, before any database is asked.
            con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            # odq:sqlite: SQLite's own log moved into the copy.
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        finally:
            con.close()
    except sqlite3.Error as e:
        if damage_of(dest):
            # What becomes of a damaged one is create()'s to say.
            return
        system.warn(f"the database could not be made whole for the backup ({e}); copied as it is")


def one_file():
    """The stopped server's SQLite database in one file (one_file.py), so that a copy of dmtq.db3 is all of it. In a container of
    what the admin pages ran, on their folders and as their user: the one image that is here whatever release the folder is at
    now, and data/state is that user's. What cannot be done is said and nothing is lost: the next start reads the log."""
    if network_database() or not os.path.isfile(DB) or not any(os.path.exists(DB + end) for end in ("-wal", "-journal")):
        return
    admin = system.container("admin")
    r = subprocess.run(["docker", "inspect", "-f", "{{.Image}} {{.Config.User}}", admin], capture_output=True, text=True)
    # (Containers that were removed another way: there is nothing to run it in.)
    if r.returncode != 0 or len(r.stdout.split()) != 2:
        return
    image, user = r.stdout.split()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "one_file.py"), "rb") as script:
        r = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--user", user, "--volumes-from", admin,
                            "--entrypoint", "python3", image, "-I", "-", "/data/dmtq.db3"],
                           stdin=script, capture_output=True, text=True)
    if r.returncode != 0:
        system.warn("the newest changes stay in data/state/dmtq.db3-wal, beside the database: "
                    + (ended.words(r.stderr.strip() or r.stdout.strip()).splitlines() or ["the container ended without a word"])[-1])


def create(reason="manual", protect=None):
    """Write one backup; returns its path, or None when there is nothing to back up yet.

    protect is an archive the pruning must keep: the one a restore is about to read. A damaged database does not become a
    backup: it would be the newest one, the first to be put back, and push a good one out. A stop says so and goes on, anything
    else ends there.
    """
    network = network_database()
    # SQLite before its first start has nothing to back up; a network database always has its tables.
    if not network and no_database():
        return None
    if not network and os.path.isdir(DB):
        return not_made(reason, "a folder is in its place")
    # Archives hold the signing key, its password and .env's passwords: owner only.
    os.makedirs(BACKUPS, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    # What it is, in the release's files' order and in lower case, as the admin pages name theirs.
    archive = os.path.join(BACKUPS, f"opendmtq-server-backup-{stamp}-{reason}.tar.gz")
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = os.path.join(tmp, "dmtq.db3")
        if network:
            _snapshot_network(db_copy)
        else:
            _snapshot_db(db_copy)
            detail = damage_of(db_copy)
            if detail:
                return not_made(reason, detail)
        # Under another name until it is whole: on a full disk, half an archive would be listed as the newest backup and
        # push a good one out.
        partial = archive + ".part"
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            # Added songs' music and video hardly compress: with many of them the archive stores everything as it is
            # (gzip level 0, still a .tar.gz), as the admin pages' backups do.
            songs = os.path.join(DATA, "custom", "songs")
            size = sum(os.path.getsize(os.path.join(d, n)) for d, _, names in os.walk(songs) for n in names)
            level = 0 if size > STORE_ONLY_FROM else 6
            with os.fdopen(fd, "wb") as f, tarfile.open(fileobj=f, mode="w:gz", compresslevel=level) as tar:
                os.fchmod(fd, 0o600)
                tar.add(db_copy, arcname="dmtq.db3")
                # The key that lets new APKs install over old ones: a new key is a new app next to the old one.
                if os.path.isdir(KEYSTORE):
                    tar.add(KEYSTORE, arcname="keystore")
                if os.path.isfile(ENV_FILE):
                    tar.add(ENV_FILE, arcname="env")
                # Added songs and hidden flags: the database's records refer to their ids. The folder itself goes in
                # even when empty: it says that this server had none then, and a restore removes later ones.
                folder = tarfile.TarInfo("custom")
                folder.type, folder.mode, folder.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
                tar.addfile(folder)
                for name in ("songs", "hidden.json", "ids.json"):
                    item = os.path.join(DATA, "custom", name)
                    if os.path.exists(item):
                        tar.add(item, arcname=f"custom/{name}")
        except BaseException as e:
            if os.path.exists(partial):
                os.remove(partial)
            if ended.disk_full(e):
                system.die(f"no backup was made: {ended.DISK_FULL}")
            raise
        os.replace(partial, archive)
    # Run as root, the archive goes to the container user like the rest of data/ (the admin pages
    # list, download and restore it).
    system.own_data_dirs(subs=("backups",))
    # Never this one, whatever this computer's clock says.
    prune(protect, archive)
    return archive


def not_made(reason, detail):
    """No backup of a damaged database (create()): said with the way back."""
    (system.warn if reason == "stop" else system.die)(f"no backup was made: {damaged_words(detail)}")


def by_stamp(names):
    """Backups' names oldest first by the time in them, which every way of naming shares: before 0.11.0 ("opendmtq-"), since
    ("opendmtq-server-backup-"), and as 0.11.0's first builds did ("OpenDMTQ-Server-Backup-"). Letter by letter the ways sort apart
    from each other."""
    stamp = re.compile(r"\d{8}-\d{6}")
    return sorted(names, key=lambda n: (stamp.search(n).group(0) if stamp.search(n) else "", n))


def old_backups(names):
    """The backups among names that newer ones of their kind push out, oldest first. Each kind is counted alone: thirty players
    reset in an evening leave the day's backups and the one from before an update where they are. One brought in by hand on the
    admin pages stays until it is deleted by hand, and so does another server's data (NOT_OWN): nothing else would make either
    again. The first one before the newest update stays whatever came after it: a start that fails and is tried again may have
    kept the tables half changed since."""
    kinds, gone = {}, []
    for name in by_stamp(n for n in names if n.lower().startswith("opendmtq-") and n.endswith(".tar.gz")
                         and not any(part in n for part in NOT_OWN)):
        kind = next((kind for kind, parts in KINDS if any(part in name for part in parts)), "hand")
        kinds.setdefault(kind, []).append(name)
    for kind, files in kinds.items():
        old = files[:-(KEPT_DAILY if kind == "daily" else KEPT_EACH)]
        if kind == "update" and old:
            # The release each came from, as its name says it.
            release = [re.search(r"-(update(?:-from-\d+\.\d+\.\d+)?|deploy)", n).group(1) for n in files]
            old = [n for n in old if n != files[release.index(release[-1])]]
        gone += old
    return by_stamp(gone)


def prune(*protect):
    """Takes away what newer backups push out (old_backups), but for those in protect (paths, None for none)."""
    keep = {os.path.abspath(path) for path in protect if path}
    for old in old_backups(os.listdir(BACKUPS)):
        if os.path.abspath(os.path.join(BACKUPS, old)) not in keep:
            os.remove(os.path.join(BACKUPS, old))


# How much of an archive is read at a time on the way to its end, where the gzip stream's check is.
READ_PIECE = 1024 * 1024


def changed_since_made(path):
    """Words for an archive whose gzip stream does not check out to its end, or None when it reads whole (and for a file
    that is no gzip stream at all, which tar then refuses). The check is the CRC-32 and the length at the stream's end,
    which tar alone never reads, as it stops at the tar's own end: with many added songs an archive is stored
    uncompressed, and a byte of the database changed after it was made would go live. The admin pages read a backup the
    same way before they keep or restore it (tools/opendmtq_tools/admin/backups.py, read_whole)."""
    import gzip
    try:
        with open(path, "rb") as raw:
            # Every gzip stream starts with these two bytes.
            if raw.read(2) != b"\x1f\x8b":
                return None
            raw.seek(0)
            with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
                while stream.read(READ_PIECE):
                    pass
    except (gzip.BadGzipFile, EOFError, zlib.error):
        return "it changed or was cut short after it was made"
    return None


def locate(name, database=True):
    """The archive to restore: a name from `opendmtq backups`, or the path of one copied here.

    Stops, before anything has changed, when there is no such file, it changed or was cut short after it was made, or (with
    database, a whole restore) it holds no database. A restore of the signing key alone (database False) reads its key and
    nothing else, and checks the key itself (restore_key).
    """
    path = os.path.join(BACKUPS, name)
    if os.sep in name or not os.path.isfile(path):
        path = os.path.abspath(os.path.expanduser(name))
    if not os.path.isfile(path):
        system.die(f"no such backup: {name} (./opendmtq backups lists them)")
    # Read to its end first: the archive's own check says whether its bytes are the ones it was made with.
    changed = changed_since_made(path)
    if changed:
        system.die(f"{name} cannot be restored: {changed}")
    if not database:
        # The key's own checks are restore_key's: nothing of the database is read or put back.
        return path
    try:
        with tarfile.open(path) as tar:
            has_db = any(m.name == "dmtq.db3" and m.isfile() for m in tar.getmembers())
    except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
        system.die(f"{name} is not a backup archive ({e})")
    if not has_db:
        system.die(f"{name} holds no database")
    # The server cannot start on anything else, and the current database would already be replaced.
    problem = database_problem(path)
    if problem:
        system.die(f"{name} cannot be restored: {problem}")
    return path


def database_problem(archive):
    """Why the database in an archive is not one a server can use, or None. As the admin pages check."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            with tarfile.open(archive) as tar:
                member = next(m for m in tar.getmembers() if m.name == "dmtq.db3" and m.isfile())
                with tar.extractfile(member) as src, open(os.path.join(tmp, "dmtq.db3"), "wb") as out:
                    shutil.copyfileobj(src, out)
            con = sqlite3.connect(os.path.join(tmp, "dmtq.db3"))
            try:
                # odq:sqlite: an archive's database is a SQLite file from every database: its own check.
                if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    return "its database is damaged"
                # odq:sqlite: the archive's own tables, before the migrations bring it to this release's schema.
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            finally:
                con.close()
        except (sqlite3.Error, OSError, tarfile.TarError, EOFError, zlib.error) as e:
            return f"its database cannot be read ({ended.words(e, tmp)})"
    return None if {"Member", "Play"} <= tables else "it does not hold a game database"


def newest_own(leave_out=NOT_OWN):
    """The newest backup of this server's own data (an uploaded one came from elsewhere, and another server's data kept
    before a move replaced it holds nothing of this server's), or None; leave_out: the kinds left out by their name's
    part."""
    return next((f for f in listing() if not any(part in f for part in leave_out)), None)


def newest_good():
    """The newest backup of this server's own data that can be put back, or None: one made of a damaged database, as 0.13.0 and before
    made them, or changed since it was made puts nothing back (tools/opendmtq_tools/repair.py newest_backup())."""
    for name in listing():
        path = os.path.join(BACKUPS, name)
        # (One that this disk has no room to look at is good until a restore finds otherwise.)
        if not any(part in name for part in NOT_OWN) and not changed_since_made(path) and \
                ended.DISK_FULL in (database_problem(path) or ended.DISK_FULL):
            return name
    return None


def listing():
    """Backup file names, newest first."""
    if not os.path.isdir(BACKUPS):
        return []
    # By the time in the name, then the name: the names from 0.11.0 on sort before the older ones letter by letter.
    return sorted((f for f in os.listdir(BACKUPS) if f.endswith(".tar.gz")),
                  key=lambda f: (m.group(0) if (m := re.search(r"\d{8}-\d{6}", f)) else "", f), reverse=True)


def kept_words(known, cli):
    """What a restore says of the accounts and the sign-in services beside "restored", as the Backups page does (known: what
    data/move.py put_kept() answered, {} of tools that say nothing yet), with the commands there are for it: lines, none where
    everything came and works."""
    lines, left = [], []
    if known.get("accounts_left"):
        left.append(db.counted(known["accounts_left"], "account", "accounts"))
    left += [f"the sign-in service {name}" for name in known.get("providers_left", ())]
    if left:
        lines.append(f"not taken from the backup, as this server keeps its own accounts and sign-in services: {', '.join(left)}. "
                     f"To have the backup's: {cli} delete-data database, then the restore again")
    lines += [f"this server has a sign-in service of the same name already: the backup's is called {now} here"
              for _, now in known.get("providers_named", ())]
    for one in known.get("secrets", ()):
        what, option = ("the password of its service account", "--bind-password-file") if one["kind"] == "ldap" else ("its client secret", "--client-secret-file")
        lines.append(f"people can sign in with {one['name']} once {what} is entered again, as a backup does not hold the key that "
                     f"opens it: {cli} signin change \"{one['name']}\" {option} -")
    return lines


def known_of(said):
    """What keep_tokens.py's last line says of the kept, {} where it says nothing."""
    try:
        return dict(json.loads((said or "").strip().splitlines()[-1]))
    except (IndexError, TypeError, ValueError):
        return {}


def restore(name, with_key=False):
    """Put a backup's database back; also its signing key if asked, or if this install has none. Returns whether the key came, and
    what the owner has to know of the accounts and the sign-in services (kept_words()), with the name a damaged database is kept
    by ("aside")."""
    path = name if os.path.isabs(name) else os.path.join(BACKUPS, name)
    if not os.path.isfile(path):
        system.die(f"no such backup: {path}")
    # On a new machine nothing has created data/ yet. Create the folders the copy job mounts too:
    # Docker would create a missing one as root, and the key could then not be copied in.
    for sub in ("state", "apk", "custom", "server"):
        os.makedirs(os.path.join(DATA, sub), exist_ok=True)
    # Under data/, not /tmp: Docker installed as a snap cannot mount /tmp into containers.
    with tempfile.TemporaryDirectory(dir=DATA, prefix=".restore-") as tmp:
        with tarfile.open(path) as tar:
            # Only plain members with the names we wrote; never follow paths out of tmp.
            members = [m for m in tar.getmembers()
                       if (m.isfile() or m.isdir()) and not m.name.startswith("/") and ".." not in m.name]
            try:
                tar.extractall(tmp, members=members)
            except OSError as e:
                system.die(f"{os.path.basename(path)} could not be restored: {ended.words(e)}; nothing changed")
        restored = os.path.join(tmp, "dmtq.db3")
        if not os.path.isfile(restored):
            system.die(f"{path} holds no database")
        # What of the live server the restored database keeps (keep_tokens.py: the data layer's rules), run by the
        # container from here.
        shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "keep_tokens.py"), os.path.join(tmp, "keep_tokens.py"))
        # The copying container runs unprivileged; let it read the extracted files.
        os.chmod(tmp, 0o755)
        os.chmod(restored, 0o644)
        os.chmod(os.path.join(tmp, "keep_tokens.py"), 0o644)
        # Written through containers so it works whoever owns data/state. The restored file is made ready beside the
        # live one first, then brought to this release's schema by the migrations' runner (the path every old SQLite
        # database takes: a backup of any release restores).
        ready(os.path.basename(path), system.compose("--profile", "tools", "run", "--rm", "--no-deps", "--entrypoint", "sh",
                                                     "tools", "-c", f"mkdir -p /data/state && cp /in/dmtq.db3 {RESTORING}",
                                                     extra_env={"IMPORT_FROM": tmp}, check=False, capture=True))
        prepare_restored(os.path.basename(path))
        if network_database():
            # The network database takes the backup's rows in one transaction, today's kept (data/move.py
            # restore_into); the prepared copy goes after.
            answer = db.Container(system.db_step).run("restore-into", database_environ(), RESTORING)
            remove_restoring()
            if not answer.get("ok"):
                system.die(f"{os.path.basename(path)} could not be restored: "
                           + db.why_words(answer.get("why"), answer.get("detail", ""), db.where_of(answer))
                           + "; nothing changed")
            known = answer.get("known") or {}
        else:
            # Today's tokens, accounts, webhooks, sign-ins, numbers and keys read from the live database (through its
            # log, which holds the newest) and put in the copy, which then takes the live one's place.
            mounts, variables = system.tools_mounts()
            passed = []
            for key in variables:
                passed += ["-e", key]
            said = system.compose("--profile", "tools", "run", "--rm", "--no-deps", *mounts, *passed, "--entrypoint", "python3",
                                  "tools", "-I", "/in/keep_tokens.py", "/data/state/dmtq.db3", RESTORING,
                                  extra_env=dict(variables, IMPORT_FROM=tmp), check=False, capture=True)
            ready(os.path.basename(path), said)
            known = known_of(said.stdout)
        # Added songs travel with the records that refer to them. They go back as the admin pages' restore puts them back:
        # in the tools container, through songs.put_back, which copies them and makes the song list for them in one go
        # under the songs' lock. The admin pages stay up through a restore, and an add, a hide or a removal there waits
        # until both are done, instead of reading songs half copied or being undone by the copy. Without client data (a
        # new machine) the list has the added songs alone until `up`, after the import, makes it again.
        custom = os.path.join(tmp, "custom")
        if os.path.isdir(custom):
            # The container runs unprivileged, as the user data/ is handed to: everything unpacked must be readable to it,
            # whatever modes the archive gave (one from another server may hold files only their owner could read).
            for folder, _, files in os.walk(custom):
                os.chmod(folder, 0o755)
                for file_name in files:
                    os.chmod(os.path.join(folder, file_name), 0o644)
            # /in is this unpacked archive, read-only (IMPORT_FROM); the container's /custom is data/custom. What it
            # copies is the container user's from the start, as the admin pages' files are. Its output is kept: what it
            # says it did decides what is said here.
            job = system.tool("songs", "put-back", "/in/custom", extra_env={"IMPORT_FROM": tmp}, capture=True)
            said = put_back_said(job.stdout)
            # The database is the backup's by now; a second restore puts the songs back with it (and saves this state
            # first, as every restore does). Named as `restore` finds it: by its name in data/backups, else its path.
            again = os.path.basename(path) if os.path.dirname(os.path.abspath(path)) == os.path.abspath(BACKUPS) else path
            if job.returncode != 0 or said is None:
                # What the container said, its traceback included, before why this stops.
                sys.stderr.write((job.stdout or "") + (job.stderr or ""))
            if job.returncode != 0:
                system.die(f"the added songs in {os.path.basename(path)} could not be put back (see above); its database "
                           f"is restored. Restore it again: ./opendmtq restore {again}")
            if said is None:
                # A tools image older than this command line knows no put-back: it ignores the words and makes the song
                # list of today's songs, and would let this restore pass with them in place of the backup's.
                system.die(f"the tools image is older than this command line and did not put the added songs in "
                           f"{os.path.basename(path)} back; its database is restored. Bring the image up to date "
                           "(./opendmtq up builds it; with images named in .env, load this version's), then restore "
                           f"again: ./opendmtq restore {again}")
            if not said.get("rebuilt"):
                # The songs are back all the same: the next start makes their list.
                system.warn(f"the added songs are back, but their song list was not made anew ({said.get('why_not')}); "
                            "./opendmtq up makes it")
        # Without --with-key a key is restored only where none exists, because replacing a live key
        # means apps built since cannot be updated. (The pre-restore backup keeps the current one.)
        ks = os.path.join(tmp, "keystore")
        if os.path.isdir(ks) and (with_key or not os.path.isdir(KEYSTORE)):
            shutil.rmtree(KEYSTORE, ignore_errors=True)
            shutil.copytree(ks, KEYSTORE)
            system.own_data_dirs()
            return True, known
        if os.path.isdir(ks) and key_digest(ks) != key_digest(KEYSTORE):
            # A backup from another server (a move to a new PC): its players' phones only take an
            # update signed with the key in the backup.
            system.warn(f"{os.path.basename(path)} holds another signing key than this server's. If this is a "
                        "move from another PC, its players' phones can only update with that key: restore "
                        f"again with ./opendmtq restore {os.path.basename(path)} --with-key")
    return False, known


def ready(name, step):
    """A step before the restored copy takes the live database's place: one that failed ends the restore, the copy gone and nothing else
    changed."""
    if step.returncode == 0:
        return
    remove_restoring()
    said = (step.stdout or "") + (step.stderr or "")
    system.die(f"{name} could not be restored: {ended.DISK_FULL if ended.disk_full(said, os.path.dirname(DB)) else db.last_words(said)}; nothing changed")


def kept_key_folder(when=None):
    """Where the signing key in place goes when another takes its place: a folder of its own beside it, named by the time
    (keystore-before-20261201-140500). Beside the key rather than in a backup: an archive with no database is one no
    restore takes, and the daily backups' pruning would push it out; here it is never pruned, and putting it back is one
    rename."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when))
    return f"{KEYSTORE}-before-{stamp}"


def restore_key(path):
    """Put the signing key of the backup at path in place of this server's, and nothing else of it: the database, the
    added songs and the settings stay as they are (a whole restore would take them back to the backup's day too). The key
    in place, when there is one, goes to a folder of its own beside it (kept_key_folder). Returns that folder, or None when
    there was no key in place. Stops, nothing changed, when the archive holds no key, or holds the one in place already."""
    name = os.path.basename(path)
    # Under data/, as a whole restore unpacks: the same disk as the key's folder.
    os.makedirs(os.path.join(DATA, "apk"), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA, prefix=".restore-key-") as tmp:
        try:
            with tarfile.open(path) as tar:
                # The key's folder alone, plain files with the names a backup writes there: never a path out of tmp.
                members = [m for m in tar.getmembers() if m.isfile() and m.name.startswith("keystore/")
                           and "/" not in m.name[len("keystore/"):] and ".." not in m.name]
                tar.extractall(tmp, members=members)
        except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
            system.die(f"{name} is not a backup archive ({e}); nothing changed")
        restored = os.path.join(tmp, "keystore")
        if key_digest(restored) is None:
            system.die(f"{name} holds no signing key; nothing changed")
        if key_digest(restored) == key_digest(KEYSTORE):
            system.die(f"the signing key in {name} is the one in place already; nothing changed")
        kept = None
        if os.path.isdir(KEYSTORE):
            # The key in place stays within reach: apps signed with it since update only with it. A folder whose key is gone
            # (the password of it left) is put aside too, but no key was kept.
            aside = kept_key_folder()
            kept = aside if key_digest(KEYSTORE) is not None else None
            os.replace(KEYSTORE, aside)
        shutil.copytree(restored, KEYSTORE)
    # The key is the containers' user's to read, as every file of data/ (a run as root hands them over).
    system.own_data_dirs(subs=("apk",))
    return kept


def prepare_restored(name):
    """The restored copy (RESTORING) brought to this release's schema by the migrations' runner, in the server's own
    image: SQLite's steps of every older release, then the versions, as every old database takes them at a start. Stops,
    the copy gone and nothing else changed, when the runner cannot (a backup of a newer release, a damaged database)."""
    system.build("server")
    r = system.compose("run", "--rm", "--no-deps", "--entrypoint", "php", "server", SETUP_DB, "--snapshot",
                       RESTORING_IN_SERVER, check=False, capture=True)
    if r.returncode == 0:
        return
    remove_restoring()
    said = db.last_words((r.stdout or "") + (r.stderr or ""))
    if r.returncode == 4:
        system.die(f"{name} cannot be restored here: it was made by a newer OpenDMTQ ({said}); nothing changed")
    system.die(f"{name} cannot be restored: its database could not be prepared ({said or f'exit {r.returncode}'}); "
               "nothing changed")


def remove_restoring():
    """The restored copy and its migration's lock gone from beside the live database."""
    system.compose("--profile", "tools", "run", "--rm", "--no-deps", "--entrypoint", "sh", "tools", "-c",
                   f"rm -f {RESTORING} {RESTORING}-wal {RESTORING}-shm {RESTORING}-journal {RESTORING}.lock",
                   check=False, capture=True)


def put_back_said(output):
    """What the tools container's `songs put-back` says it did, from its output: its last line that is JSON, when that has
    put_back in it. None when there is no such line: a tools image from before put-back says what the start's rebuild
    did instead."""
    for line in reversed((output or "").splitlines()):
        try:
            said = json.loads(line)
        except ValueError:
            # Anything else the job wrote (a warning, compose's own words) is passed over.
            continue
        return said if isinstance(said, dict) and "put_back" in said else None
    return None


def key_digest(folder):
    """SHA-256 of the signing key in a keystore folder, or None."""
    try:
        with open(os.path.join(folder, "opendmtq.jks"), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None
