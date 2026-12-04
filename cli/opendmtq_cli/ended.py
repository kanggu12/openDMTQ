"""Why a server ended as it started: its own words for what stopped it, from what it wrote, else the end of its log as it is. For both
command lines: Docker Compose's (system.ended) and the host install's (opendmtq_host/commands.py). And a full disk's words for both."""

import itertools
import json
import re
import shutil

# How every line of the server's own begins.
OURS = "opendmtq: "
# What its first page is served with: the start is over there, and nothing from before is why the server ended later.
SERVES = " serving http://"
# The last line of a start in JSON lines whose database could not be prepared: it says that, not why (server/entrypoint.sh).
ENDED_WITH = "could not be prepared (setup-db.php ended with "
# How the host program marks, in its own log, what it stopped with (output.die).
MARK = "error: "
# What begins every line of that log (server.setup_logging).
TIME = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ")
# How many of a log's last lines are shown where nothing says why.
SHOWN = 12


# A full disk, or a person's share of one used up, as the systems and SQLite say it; and SQLite's words for what a full disk is but one
# reason of: a file beside the database could not grow, or not be made, or a copy of it not be finished. (The tools have the same: data/sqlite_file.py disk_full().)
FULL = re.compile(r"no space left on device|disk quota exceeded|not enough space on the disk|disk is full|\[Errno (28|122)\]|\[WinError (39|112)\]", re.I)
MAY_BE_FULL = re.compile(r"disk I/O error|unable to open database file|not an error", re.I)
# A disk with less left than this is full to SQLite, whose log and its index grow by whole pieces.
NO_ROOM = 1024 * 1024
DISK_FULL = "the disk is full"


def disk_full(error, folder=""):
    """True when an error, or the words for one, says that the disk is full. folder: where the file is, for words that may mean it."""
    if FULL.search(str(error)) or getattr(error, "errno", None) in (28, 122):
        return True
    try:
        return bool(folder and MAY_BE_FULL.search(str(error)) and shutil.disk_usage(folder).free < NO_ROOM)
    except OSError:
        return False


def words(error, folder=""):
    """An error as it is said to a person: a full disk as one, else its own words."""
    return DISK_FULL if disk_full(error, folder) else str(error).strip() or (type(error).__name__ if isinstance(error, BaseException) else "")


def reason(lines):
    """The server's own words for what stopped it, from the lines it wrote to its errors: the last that begins with its name, with
    what follows it, as a database's words may take several lines. "" when none of them begins so."""
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith(OURS):
            return " ".join(line.strip() for line in lines[i:] if line.strip()).removeprefix(OURS)
    return ""


def signal_of(code):
    """The signal a program was ended by, from its exit status as Docker gives it (128 and the signal) or Python (the signal,
    negative); 0 when it ended by itself."""
    return -code if code < 0 else code - 128 if 128 < code <= 192 else 0


def how(code, memory=False):
    """How a program ended, in words; memory: the system ended it for lack of it."""
    if memory:
        return "there was not enough memory for it"
    number = signal_of(code)
    return f"ended from outside by signal {number}" if number else f"exit status {code}"


def lines_of(out, err):
    """A container's log as `docker logs --timestamps` gives it, its two streams, in the order it was written: [(a problem's, the line)].
    A line on the errors' stream is a problem's; of JSON lines, which all go to the other, one of that level."""
    found = []
    for text, problem in ((out, False), (err, True)):
        for line in (text or "").splitlines():
            when, _, said = line.partition(" ")
            bad = problem
            if said.startswith("{"):
                try:
                    record = json.loads(said)
                    said, bad = str(record["message"]), record.get("level") in ("warning", "error")
                except (ValueError, KeyError, TypeError):
                    # A line of something else that begins so.
                    pass
            found.append((when, bad, said))
    # (Sorted by the time alone: lines of one moment keep the order of their stream.)
    return [(bad, said) for when, bad, said in sorted(found, key=lambda one: one[0])]


def of_lines(errors, code):
    """A program's own words for why it ended, from what it wrote to its errors and its exit status, or ""."""
    # Ended from outside: what it wrote before that is about something else.
    return "" if signal_of(code) else reason(errors)


def of_log(log, code):
    """The server's own words for why it ended, from its last start's log (lines_of) and its exit status, or ""."""
    started = [i for i, (_, said) in enumerate(log) if SERVES in said]
    return of_lines([said for bad, said in log[started[-1] + 1 if started else 0:] if bad and ENDED_WITH not in said], code)


def of_host_log(lines, code):
    """What the host program stopped with, from its own log's lines since it started and its exit status, or "": the last that is marked
    as it, and what follows on lines of their own."""
    marked = [i for i, line in enumerate(lines) if TIME.sub("", line).startswith(MARK) and TIME.match(line)]
    if signal_of(code) or not marked:
        return ""
    first, rest = lines[marked[-1]], lines[marked[-1] + 1:]
    more = list(itertools.takewhile(lambda line: not TIME.match(line), rest))
    return "\n".join([TIME.sub("", first).removeprefix(MARK), *more])


def end_of(lines, where):
    """The end of a log as it is, for a server that ended without a word of why: its last lines under one that says where all of it is."""
    last = [line.rstrip() for line in lines if line.strip()][-SHOWN:]
    return f"The end of its log ({where}):\n" + "\n".join(f"  {line}" for line in last) if last else f"Its log is empty ({where})"
