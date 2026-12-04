"""Every way a server's SQLite file goes bad, for the tests of what the server does about it: this package's, and by hand the ones that
go from a start's words to playing again (tests/lifecycle/compose.sh, tests/host/run.sh): spoil.py FILE KIND."""

import os
import sys

# Each with what it is then (opendmtq_tools/data/sqlite_file.py state()): its start overwritten, its middle, cut to half, nothing in it,
# another file, a folder of its name, nothing there.
KINDS = {"start": "damaged", "middle": "damaged", "half": "damaged", "empty": "none", "text": "damaged", "folder": "damaged", "gone": "none"}


def spoil(path, kind):
    """The database file at path gone bad that way."""
    size = os.path.getsize(path)
    if kind == "start":
        with open(path, "r+b") as f:
            f.write(b"\0" * 4096)
    elif kind == "middle":
        with open(path, "r+b") as f:
            f.seek(size // 2 // 4096 * 4096)
            f.write(b"\xa7" * (size // 4))
    elif kind in ("half", "empty"):
        os.truncate(path, size // 2 if kind == "half" else 0)
    elif kind == "text":
        # In its place, so that it stays its user's.
        with open(path, "w", encoding="utf-8") as f:
            f.write("This is not a database.\n" * 40)
    else:
        os.remove(path)
        if kind == "folder":
            os.mkdir(path)


if __name__ == "__main__":
    spoil(sys.argv[1], sys.argv[2])
