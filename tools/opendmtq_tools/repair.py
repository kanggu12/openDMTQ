"""The repair: a look at everything the server can make again by itself, and each thing put back that is not right. The
admin pages' Server page and the API run it (with what only they can do besides), and both command lines run it as
`python -m opendmtq_tools.repair` (./opendmtq repair).

Each step answers (state, detail): "ok" (as it should be), "fixed" (it was not, and now is), "bad" (it is not, and this
cannot put it back: detail says what was found), or "skip" (nothing to look at here). The pages say each in their words
(repair.<step>.<state>); this module's own lines, for the command lines, are in English.

The steps: the server's folders; the database's integrity; the owner's sign-in for the players' site (ServerKey owner); the
song list, made again from what was imported and added; the phone app (is there one built for this address); and the
program's own files against the install's list of them (manifest.py), each one put back from the install's release where
it knows it.
"""

import functools
import gzip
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
import zlib

from . import manifest, owner, server_data
from .data import sqlite_file as db_file
from .data.db import DbError
from .data.move import MoveError

# The steps, in the order they run and are shown.
STEPS = ("folders", "database", "owner", "songs", "app", "files")
# The states a step that is still not right ends in: "bad", and for the database a file that is gone while what the server
# made beside it says it had one ("missing"), which a backup puts back, and one the server may not read and write ("denied").
NOT_RIGHT = ("bad", "missing", "denied")
# The command's status for that missing database (1 for anything else not right): the command lines then leave the server
# as it is instead of starting it, which would make a new, empty database in the missing one's place.
DATABASE_MISSING = 3
# The note a start leaves beside the SQLite file when it found the file gone while the server had one (missing()) and went
# on with a new, empty one, as every start makes one: {"at": its Unix seconds, "backup": the newest backup's name or "",
# "empty": true}. The admin pages' Status page says it while it is there; a restore that succeeds and the database's
# deletion take it away (clear_lost).
LOST_FILE = "database-lost.json"


def folders(layout):
    """The folders the server keeps its state in, made where they are missing (a folder deleted by hand)."""
    wanted = [layout.state, os.path.join(layout.state, "live"), os.path.join(layout.state, "live-rec"),
              os.path.join(layout.apk, "out"), layout.custom, layout.backups, layout.logs]
    made = []
    for folder in wanted:
        if not os.path.isdir(folder):
            try:
                os.makedirs(folder, exist_ok=True)
                made.append(folder)
            except OSError:
                # One that cannot be made: said as such, the rest goes on.
                return "bad", folder
    return ("fixed", ", ".join(made)) if made else ("ok", "")


def backups_of(folder, leave_out=server_data.NOT_OWN):
    """The backups of this server's own data in folder, oldest first by the time in their names (as the lists sort them):
    uploaded ones came from elsewhere, and another server's data kept before a move replaced it holds nothing of this
    server's, so neither says anything of what it had (leave_out: the kinds left out by their name's part)."""
    try:
        names = [n for n in os.listdir(folder)
                 if n.endswith(".tar.gz") and not any(part in n for part in leave_out)]
    except OSError:
        return []
    # The time in the name, then the name: the names of 0.11.0 on and the older ones in one order.
    return sorted(names, key=lambda n: (m.group(0) if (m := re.search(r"\d{8}-\d{6}", n)) else "", n))


@functools.lru_cache(maxsize=64)
def holds_a_database(path, size, changed):
    """Whether the backup at path is whole and holds a whole game database: read to its end, which is where its own check is. One
    that was made of a damaged database, as Docker Compose's command line made them until 0.13.0, puts nothing back. (size,
    changed: the file's, so that one read once is not read again while it is the same.)"""
    try:
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path), prefix=server_data.WORK_PREFIX) as tmp:
            copy = os.path.join(tmp, "dmtq.db3")
            with gzip.open(path) as stream:
                with tarfile.open(fileobj=stream, mode="r|") as tar:
                    for member in tar:
                        if member.name == "dmtq.db3" and member.isfile():
                            with open(copy, "wb") as out:
                                shutil.copyfileobj(tar.extractfile(member), out)
                while stream.read(1 << 20):
                    pass
            if db_file.state(copy)[0] != "ok":
                return False
            con = sqlite3.connect(copy)
            try:
                # odq:sqlite: a backup's database is always a SQLite file.
                return {"Member", "Play"} <= {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            finally:
                con.close()
    except (gzip.BadGzipFile, EOFError, zlib.error, tarfile.TarError, sqlite3.Error):
        return False
    except OSError:
        # No room for the copy, no right to read it: nothing against the backup itself. Its restore says what it is.
        return True


def newest_backup(folder):
    """The newest backup of this server's own data in folder that can be put back, or None."""
    for name in reversed(backups_of(folder)):
        path = os.path.join(folder, name)
        try:
            found = os.stat(path)
        except OSError:
            # Gone since the list was read.
            continue
        if holds_a_database(path, found.st_size, found.st_mtime_ns):
            return name
    return None


def had_a_database(layout):
    """True when what the server made beside its database says it had one: a backup it made (of its own data, or of
    another server's data before a move replaced it with its own: a move is made from a database), the app's signing key
    (made at its first build, after its start made the database), or an app it built. A new server has none of these."""
    built = os.path.join(layout.apk, "out", "latest.json")
    key = os.path.join(layout.apk, "keystore", "opendmtq.jks")
    # Any backup but an uploaded one, which came from elsewhere.
    made = backups_of(layout.backups, leave_out=("-uploaded",))
    return bool(made) or os.path.isfile(key) or os.path.isfile(built)


def sqlite_file(layout):
    """The SQLite file the server keeps its data in: the one the settings name (DATABASE_URL's sqlite:, else OPENDMTQ_DB),
    or None on a network database."""
    if layout.network:
        return None
    return getattr(layout.settings, "path", "") or layout.db


def gone(path):
    """True when there is no database at path: nothing, or an empty file, which SQLite takes for a new one."""
    try:
        return not os.path.isdir(path) and os.path.getsize(path) == 0
    except OSError as e:
        return isinstance(e, FileNotFoundError)


def missing(layout):
    """The newest backup's name ("" for none) when the database's file is gone, or empty, while the server had one
    (had_a_database): a start makes a new, empty one in its place. None while it is there, on a network database, and on a new
    server. Only a look at the files while it is there: a start asks it every time."""
    path = sqlite_file(layout)
    if path is None or not gone(path) or not had_a_database(layout):
        return None
    # (Deleting the database on purpose empties its tables and keeps its file: a file that is gone was lost.)
    return newest_backup(layout.backups) or ""


def note_lost(layout, backup):
    """A start found the database gone (missing()) and goes on with a new, empty one: noted beside it (LOST_FILE) for the
    admin pages, whole or not at all. One already there stays as it is: the first start that found it gone is the one the
    note is about. Returns the note's path, or None where it cannot be written."""
    folder = os.path.dirname(sqlite_file(layout) or layout.db)
    path = os.path.join(folder, LOST_FILE)
    if os.path.isfile(path):
        return path
    try:
        os.makedirs(folder, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix=".database-lost-", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time()), "backup": backup, "empty": True}, f)
        # Readable by the admin pages' user as the rest of the state folder (mkstemp makes it the owner's alone).
        os.chmod(part, 0o644)
        os.replace(part, path)
    except OSError:
        return None
    return path


def lost_note(folder):
    """The note a start left in the database's folder (LOST_FILE) as a dict, or None."""
    try:
        with open(os.path.join(folder, LOST_FILE), encoding="utf-8") as f:
            note = json.load(f)
    except (OSError, ValueError):
        return None
    return note if isinstance(note, dict) else None


def clear_lost(folder):
    """The note taken away (a restore that succeeded, the database deleted): True when there was one."""
    try:
        os.remove(os.path.join(folder, LOST_FILE))
    except OSError:
        return False
    return True


def database(layout):
    """SQLite's own full check of the database file; a network database's look: it answers and takes writes (its server
    keeps it whole). A damaged one cannot be put back here: a backup can (its restore). A file that is gone, or empty, while the
    server had one (missing()) is "missing", with the newest backup's name: a start would make a new, empty one in its
    place. One the server may not read and write is "denied", with its path."""
    if layout.network:
        try:
            with server_data.database(layout.environ) as con:
                read_only = con.read_only()
        except DbError as e:
            return "bad", str(e)
        return ("bad", "the database takes no writes") if read_only else ("ok", "")
    path = sqlite_file(layout)
    state, detail = db_file.state(path, full=True)
    if state == "none":
        lost = missing(layout)
        # Gone: the newest backup holds what it had (none: said without one). On a new server its start makes it.
        return ("skip", "") if lost is None else ("missing", lost)
    if state == "denied":
        return "denied", path
    return ("ok", "") if state == "ok" else ("bad", detail)


def damaged(layout):
    """What a start looks at: the SQLite file's damage in SQLite's words, and the newest backup's name that puts the data back (""
    for none); None while it is whole, or there is none. The whole file is read, but not each index against its table."""
    if layout.network:
        return None
    state, detail = db_file.state(sqlite_file(layout))
    return (detail, newest_backup(layout.backups) or "") if state == "damaged" else None


def damaged_words(found):
    """What a command line says of damaged()'s answer: what is wrong, and the command that puts it right."""
    detail, newest = found
    return f"the database is damaged ({detail}). " + back_words(newest)


def back_words(newest):
    """What puts the data of a damaged database back: the newest backup's restore; without a backup, the command that starts over."""
    if newest:
        return f"The newest backup puts the data back: {cli()} restore {newest}"
    return (f"No backup of this server's is here to put back; {cli()} delete-data database --no-backup puts a new, empty database in "
            "its place and keeps the damaged one beside it")


def owner_file(layout, user, password):
    """The owner's sign-in for the players' site, in the server's database (ServerKey owner), as the admin pages write it
    at their start."""
    if not password:
        # Nothing to write it from here (the Docker tools see no password): the admin pages write it at their start.
        return "skip", ""
    if not layout.network and gone(layout.db):
        # No database yet: the admin pages write it once the server's start made one.
        return "skip", ""
    try:
        with server_data.database(layout.environ) as con:
            done = owner.write_key(con, user or "admin", password)
    except DbError as e:
        return "bad", str(e)
    return {"kept": ("ok", ""), "written": ("fixed", ""), "removed": ("fixed", "")}.get(done, ("bad", done))


def song_list(layout):
    """The game's song list made again from the imported song data and the songs added, as at every start."""
    try:
        from . import songs
    except ImportError as e:
        return "skip", str(e)
    if not songs.has_game_data():
        # Nothing to make it from: the import brings the client data.
        return "skip", ""
    try:
        songs.rebuild()
    except (songs.SongError, OSError, ValueError) as e:
        return "bad", str(e)
    return "fixed", ""


def app(layout, public_host):
    """The phone app on offer: one built for this server's address, its file there. Not built here (that takes minutes):
    "bad" with what is wrong, and the caller starts the build (the admin pages' App build, the command lines' builder)."""
    base = os.path.join(layout.apk, "base")
    if not any(n.lower().endswith(".apk") for n in (os.listdir(base) if os.path.isdir(base) else [])):
        # No client to build from: the import brings one.
        return "skip", ""
    try:
        with open(os.path.join(layout.apk, "out", "latest.json"), encoding="utf-8") as f:
            made = json.load(f)
    except (OSError, ValueError):
        return "bad", "missing"
    if not os.path.isfile(os.path.join(layout.apk, "out", os.path.basename(str(made.get("file", ""))))):
        return "bad", "missing"
    if public_host and made.get("host") != public_host:
        return "bad", "other_address"
    return "ok", str(made.get("file", ""))


def files(root, version=""):
    """The program's own files against the install's list: missing or changed ones put back from the release the install
    came from (its VERSION) when there is one to ask; else said, by name. ("skip", "") without a list (a clone, Docker)."""
    listed = manifest.find(root) if root else None
    if not listed:
        return "skip", ""
    entries = manifest.read(listed)
    missing, changed = manifest.check(root, entries)
    bad = missing + changed
    if not bad:
        return "ok", str(len(entries))
    put = []
    # The release's code, by its number: the very files the list names, or none.
    if version or os.environ.get("OPENDMTQ_TARBALL"):
        try:
            put = manifest.put_back(root, entries, bad, manifest.release_url(version))
        except Exception:  # noqa: BLE001 - no network, no such release: what was found is said instead
            put = []
    left = [rel for rel in bad if rel not in put]
    if not left:
        return "fixed", ", ".join(put)
    return "bad", ", ".join(left[:8]) + (f" (+{len(left) - 8})" if len(left) > 8 else "")


# The command lines' mark for each state, as their own lines have them (cli/opendmtq_cli/look.py tag): the tag, then the
# words from the eighth column.
MARKS = {"ok": "ok", "fixed": "ok", "skip": "note", "bad": "error", "missing": "error", "denied": "error"}


def cli():
    """The command line's name on this install (in the tools container, Docker Compose's)."""
    return "OpenDMTQ.exe" if os.name == "nt" else "./opendmtq"


def words(step, state, detail, newest=None):
    """A step's outcome in the command lines' words (each a sentence of its own, not the step's state as a word). newest: the backup
    that puts a damaged database's data back ("" for none)."""
    if step == "database" and state == "bad" and newest is not None:
        return damaged_words((detail, newest))
    if step == "database" and state == "missing":
        return ("the database is missing; " + (f"the newest backup, {detail}, holds the server's data: {cli()} restore {detail} puts it back"
                                               if detail else "no backup of this server's is here to restore it from"))
    said = {
        ("folders", "ok"): "the server's folders are in place",
        ("folders", "fixed"): f"the server's folders made again: {detail}",
        ("folders", "bad"): f"a folder of the server's cannot be made: {detail}",
        ("database", "ok"): "the database is whole",
        ("database", "skip"): "no database yet: the server's start makes it",
        ("database", "bad"): f"the database cannot be used: {detail}",
        ("database", "denied"): f"the server may not read and write its database {detail}",
        ("owner", "ok"): "the owner's sign-in for the players' site is in place",
        ("owner", "fixed"): "the owner's sign-in for the players' site, written again",
        ("owner", "skip"): "the owner's sign-in for the players' site comes with the admin pages' start",
        ("owner", "bad"): f"the owner's sign-in for the players' site cannot be written: {detail}",
        ("songs", "fixed"): "the song list, made again from the game's files",
        ("songs", "skip"): "no client data yet: the song list comes with the import",
        ("songs", "bad"): f"the song list cannot be made: {detail}",
        ("app", "ok"): f"the phone app for this address: {detail}",
        ("app", "skip"): "no game client yet: the app is built once it is imported",
        ("app", "fixed"): "the phone app, built again",
        ("app", "bad"): ("the phone app was built for another address" if detail == "other_address" else
                         "no phone app for this address" if detail == "missing" else f"the phone app: {detail}"),
        ("files", "ok"): f"the program's {detail} files as its release has them",
        ("files", "fixed"): f"program files put back from the release: {detail}",
        ("files", "bad"): f"program files changed or missing: {detail}",
    }
    return said.get((step, state), f"{step}: {state}" + (f" ({detail})" if detail else ""))


def state_line(kind, text):
    """A line as the command lines write theirs (cli/opendmtq_cli/look.py state_line): on a terminal the mark in its colour
    (a green ok, a red error, as the install's and the start's own) and a long line going on under its words; plain
    anywhere else, and where the command line's look is not beside the tools (their container)."""
    try:
        from opendmtq_cli import look
    except ImportError:
        return f"  {kind:<6}{text}"
    return look.state_line(kind, text)


def line(step, state, detail, newest=None):
    """One step's line as the command lines write theirs: its mark, then its words."""
    return state_line(MARKS.get(state, "note"), words(step, state, detail, newest))


def run(layout, root="", version="", user="", password="", public_host="", say=print):
    """Every step, in order: {step: (state, detail)}, each said as it ends (a line in the command lines' words; nothing
    for a step with nothing to look at in this install, as the program's own files in a clone or a container)."""
    results = {}
    for step in STEPS:
        if step == "folders":
            result = folders(layout)
        elif step == "database":
            result = database(layout)
        elif step == "owner":
            # Nothing is written into a file that cannot be used: the sign-in comes with the database that takes its place.
            result = ("skip", "") if results["database"][0] in ("bad", "denied") else owner_file(layout, user, password)
        elif step == "songs":
            result = song_list(layout)
        elif step == "app":
            result = app(layout, public_host)
        else:
            result = files(root, version)
        results[step] = result
        if step == "files" and result[0] == "skip":
            continue
        # A damaged file's line names the backup that puts its data back.
        newest = newest_backup(layout.backups) or "" if step == "database" and result[0] == "bad" and not layout.network else None
        say(line(step, *result, newest))
    return results


def install_root():
    """The install's folder (where its list of files is), as the host program says it; empty in a container."""
    return os.environ.get("OPENDMTQ_ROOT", "")


def install_version(root):
    """The release the install came from (its VERSION file), or ""."""
    for place in (os.path.join(root, "VERSION"), os.path.join(root, "app", "VERSION")) if root else ():
        try:
            with open(place, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            continue
    return ""


def before_start(layout):
    """What a start does about the SQLite file before anything uses it, for both command lines: {"damaged": damaged()'s answer or None,
    "kept": the backup made of an older release's file before its tables change (server_data.before_update), "why": why none could be}."""
    out = {"damaged": damaged(layout), "kept": "", "why": ""}
    if out["damaged"] is None:
        try:
            out["kept"] = server_data.before_update(layout) or ""
        except (DbError, sqlite3.Error, MoveError, OSError, tarfile.TarError) as e:
            # Why, for whoever asked (the start goes on without it).
            out["why"] = db_file.words(e, os.path.dirname(layout.db))
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Docker Compose's command line asks these two: what a start has to know of the file, and how it is before a restore.
    if argv == ["before-start"]:
        print(json.dumps(before_start(server_data.Layout())))
        return 0
    if argv == ["file"]:
        print(json.dumps(db_file.state(sqlite_file(server_data.Layout()))))
        return 0
    root = install_root()
    results = run(server_data.Layout(), root=root, version=install_version(root),
                  user=os.environ.get("ADMIN_USER", ""), password=os.environ.get("ADMIN_PASSWORD", ""),
                  public_host=os.environ.get("PUBLIC_HOST", ""), say=lambda line: print(line, flush=True))
    # --build (the command lines): the app built now when it has to be, as ./opendmtq apk builds it.
    if "--build" in argv and results["app"][0] == "bad":
        print(state_line("note", "the phone app is built again for this address"), flush=True)
        built = subprocess.run([sys.executable, "-m", "opendmtq_tools.builder", "--force"]).returncode == 0
        results["app"] = ("fixed", "") if built else ("bad", "the build failed (see above)")
        print(line("app", *results["app"]), flush=True)
    # The database gone while the server had one: a status of its own, so that the command lines do not start the server
    # on a new, empty database in its place (which would leave nothing to see that it was gone).
    if results["database"][0] == "missing":
        return DATABASE_MISSING
    # A step that is still not right: the command says so with its status.
    return 1 if any(state in NOT_RIGHT for state, _ in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
