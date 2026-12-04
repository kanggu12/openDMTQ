"""The server's SQLite database as a file: whether it is there, whole, and the server's to read and write, and out of the way
where it is not. Everything that has to know asks here (a start, the repair, a backup, a restore, on the admin pages and by both
command lines), so that a file one of them calls damaged is damaged to all of them."""

import datetime
import os
import re
import shutil
import sqlite3
import urllib.parse

# What SQLite keeps beside its file: they belong to it, and would be applied to whatever takes its place.
SIDES = ("-wal", "-shm", "-journal")

# SQLite's answers that say the file is no whole database (SQLITE_CORRUPT, SQLITE_NOTADB), by number, and by its words for Python
# before 3.11, which names no number. "unsupported file format" is a header with a number in it that no SQLite has.
DAMAGED_CODES = (11, 26)
DAMAGED_WORDS = ("malformed", "is not a database", "unsupported file format")


# A full disk, or a person's share of one used up, as the systems and SQLite say it; and SQLite's words for what a full disk is but one
# reason of: a file beside the database could not grow, or not be made, or a copy of it not be finished. (The command line has the same: opendmtq_cli/ended.py.)
FULL = re.compile(r"no space left on device|disk quota exceeded|not enough space on the disk|disk is full|\[Errno (28|122)\]|\[WinError (39|112)\]", re.I)
MAY_BE_FULL = re.compile(r"disk I/O error|unable to open database file|not an error", re.I)
# A disk with less left than this is full to SQLite, whose log and its index grow by whole pieces.
NO_ROOM = 1024 * 1024


def disk_full(error, folder=""):
    """True when an error says that the disk is full: SQLite's own number for it, the systems', or their words (what passed through the
    data layer or a program's output has no more). folder: where the file is, for words that may mean it."""
    code = getattr(error, "sqlite_errorcode", None) or (getattr(error, "code", None) if not getattr(error, "state", "") else None)
    if FULL.search(str(error)) or getattr(error, "errno", None) in (28, 122) or isinstance(code, int) and code & 0xFF == 13:
        return True
    try:
        return bool(folder and MAY_BE_FULL.search(str(error)) and shutil.disk_usage(folder).free < NO_ROOM)
    except OSError:
        return False


def words(error, folder=""):
    """An error as a command line says it: a full disk as one, else its own words."""
    return "the disk is full" if disk_full(error, folder) else str(error).strip() or type(error).__name__


def says_damaged(error):
    """Whether an error of sqlite3's says that the file is damaged (a lock, a full disk or a wrong statement does not)."""
    code = getattr(error, "sqlite_errorcode", None)
    return (code or 0) & 0xFF in DAMAGED_CODES or any(words in str(error) for words in DAMAGED_WORDS)


def state(path, full=False):
    """(how the file at path is, SQLite's words for it):
    "ok"       a whole database, the server's to read and write
    "none"     nothing there, or an empty file (what a power cut leaves of one that was just made): SQLite takes it for a new
               database, so a start makes one there
    "damaged"  no database, one with damage in it, or a folder in its place
    "denied"   this user may not read and write it
    "unknown"  it could not be looked at (another program keeps it, the disk does not answer)
    full: every index against its table too (the repair's look); else the file's pages alone, which takes a fraction of the time."""
    if os.path.isdir(path):
        return "damaged", "a folder is in its place"
    try:
        if os.path.getsize(path) == 0:
            return "none", ""
    except FileNotFoundError:
        return "none", ""
    except OSError as e:
        return "denied" if isinstance(e, PermissionError) else "unknown", e.strerror or str(e)
    if not os.access(path, os.R_OK | os.W_OK):
        return "denied", ""
    try:
        found = checked(path, "ro", full)
    except sqlite3.Error as e:
        if says_damaged(e):
            return "damaged", str(e)
        try:
            # A change that a crash left half made is taken back by whoever may write, before anything can be read.
            found = checked(path, "rw", full)
        except sqlite3.Error as again:
            return "damaged" if says_damaged(again) else "unknown", str(again)
    # SQLite's list of what it found goes over lines and names its pages: what it is, is said.
    return ("ok", "") if found == "ok" else ("damaged", "database disk image is malformed")


def checked(path, mode, full):
    """The first line of SQLite's own check of the file at path: "ok" for a whole one."""
    con = sqlite3.connect(f"file:{urllib.parse.quote(os.path.abspath(path))}?mode={mode}", uri=True, timeout=30)
    try:
        # odq:sqlite: SQLite's own check of its own file.
        return con.execute("PRAGMA integrity_check(1)" if full else "PRAGMA quick_check(1)").fetchone()[0]
    finally:
        con.close()


def set_aside(path):
    """What is at path out of the way but kept, beside it: there may be no other way back to what is in it. SQLite's own files go
    with it. Its new name."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    kept, n = f"{path}.damaged-{stamp}", 1
    while os.path.lexists(kept):
        n += 1
        kept = f"{path}.damaged-{stamp}-{n}"
    os.replace(path, kept)
    for side in SIDES:
        if os.path.lexists(path + side):
            os.replace(path + side, kept + side)
    return os.path.basename(kept)
