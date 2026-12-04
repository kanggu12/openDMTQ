"""A stopped server's SQLite database in one file. While the server runs, the newest changes stand in the database's
write-ahead log beside it (dmtq.db3-wal; server/game/src/data/sqlite_upgrade.php puts the database in that mode), and its
parts are ended rather than asked to close it, so the log stays there after a stop. dmtq.db3 alone, copied or moved, then
lacks what was played last.

The host program calls fold() once everything has stopped (host/opendmtq_host), and Docker Compose's `down` runs this file
in a container of the tools image, which may write to data/state whoever this command line runs as (backup.one_file):

    python3 -I - /data/dmtq.db3 < one_file.py

Python's own modules alone, and Python 3.9 and later, as the command line.
"""

import os
import sqlite3
import sys

# How long a program of the server's that is still ending may keep the file, in seconds.
WAIT = 10


def fold(path):
    """Moves the log into the database at path and takes it away, as the last program to close a database does. Returns "" or
    why it could not: nothing is lost then, the log stays and the next start reads it."""
    # Nothing beside it (a server that was never started, a disk without the mode): not opened, which would make the file.
    if not os.path.isfile(path) or not any(os.path.exists(path + end) for end in ("-wal", "-shm", "-journal")):
        return ""
    try:
        con = sqlite3.connect(path, timeout=WAIT)
        try:
            # A read first: it takes back a commit that a crash left half written. odq:sqlite: SQLite's own file alone.
            con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            # odq:sqlite: the log into the file, emptied. Its first number is 1 when another program kept it from that.
            busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        finally:
            # The last one to close it: the log and its index go.
            con.close()
    except (sqlite3.Error, OSError) as e:
        # A damaged file, a full disk, a folder that cannot be written to.
        return str(e) or type(e).__name__
    return "another program has it open" if busy else ""


def allow(path, uid=None, gid=None):
    """The right to read and write the database's files given back to the user the server runs as (uid, gid; this command's own where
    not given), as a copy from elsewhere or a restored folder may come without. True when that user may."""
    for one in (path, path + "-wal", path + "-shm", path + "-journal"):
        try:
            found = os.stat(one)
            if uid is not None and found.st_uid != uid:
                os.chown(one, uid, gid)
            if found.st_mode & 0o600 != 0o600:
                os.chmod(one, found.st_mode & 0o777 | 0o600)
        except FileNotFoundError:
            continue
        except OSError:
            # Another user's, and this one is not root.
            return False
    return True


if __name__ == "__main__":
    # (The container was given the database to do this to: one that is not at that path there is a mistake, not nothing to do.)
    # (Nothing to say is the status 0: an empty text would end this with 1, as any text does.)
    sys.exit(fold(sys.argv[1]) or 0 if os.path.isfile(sys.argv[1]) else f"no database at {sys.argv[1]}")
