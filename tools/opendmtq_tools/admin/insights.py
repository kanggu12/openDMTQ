"""What the admin's status and log pages show: plays over time, who plays when, what the server's log says. Read-only."""

import collections
import datetime
import json
import math
import os
import re
import sqlite3
import threading
import time

from ..data.db import DbError

# The same one row per player as the rest of the admin pages (PLAYER_ROWS): passed in, to keep one copy of it.

DAY = 86400

# What a read of a table the database cannot give answers with: SQLite's errors (a plain sqlite3 connection, a test's) and
# the data layer's, every backend's.
DB_ERRORS = (sqlite3.Error, DbError)


def local_day(con, column):
    """SQL for the local day of a time column (YYYY-MM-DD on this server's clock) in con's dialect: the data layer's,
    which on SQLite is the form a plain sqlite3 connection takes too."""
    made = getattr(con, "local_day", None)
    return made(column) if made else f"date({column}, 'unixepoch', 'localtime')"


def _local_day(t):
    return datetime.datetime.fromtimestamp(t).date()


def plays_by_quarter(con, days=30, now=None):
    """Plays in each quarter of an hour of the last days, {its first second: count}: what the days and the hours of any clock are added up
    from (every time zone is whole quarters from UTC). One read of the log, with nothing to work out for each play but a remainder: the
    database's own words for a day or an hour on this server's clock cost several times as much."""
    now = now or time.time()
    try:
        # Whole seconds, as played_at holds them (PostgreSQL compares no fraction with a whole number's column): a play after
        # the moment is one after its whole second.
        return {int(start): n for start, n in con.execute("SELECT played_at - played_at % 900, COUNT(*) FROM PlayLog WHERE played_at > ? GROUP BY 1",
                                                          (math.floor(now - days * DAY),))}
    except DB_ERRORS:
        return {}


def plays_by_day(con, days=30, now=None, quarters=None):
    """Plays on each of the last days, oldest first, with the days nobody played: [(date, count), ...]. quarters: plays_by_quarter() of as many
    days or more, where it is there already."""
    now = now or time.time()
    counts = collections.Counter()
    for start, n in (plays_by_quarter(con, days, now) if quarters is None else quarters).items():
        counts[_local_day(start)] += n
    today = _local_day(now)
    return [(today - datetime.timedelta(days=n), counts[today - datetime.timedelta(days=n)]) for n in range(days - 1, -1, -1)]


def plays_by_hour(con, days=28, now=None, quarters=None):
    """Plays by day of the week (Monday first) and hour, over the last weeks: seven lists of 24. quarters as plays_by_day() takes it."""
    now = now or time.time()
    grid = [[0] * 24 for _ in range(7)]
    for start, n in (plays_by_quarter(con, days, now) if quarters is None else quarters).items():
        # The quarters that are whole within those weeks.
        if start > now - days * DAY:
            at = time.localtime(start)
            grid[at.tm_wday][at.tm_hour] += n
    return grid


def grade_counts(con):
    """Best records at each grade, S first; only the grades there are."""
    order = ["S", "A", "B", "C", "D", "E", "F"]
    found = dict(con.execute("SELECT grade, COUNT(*) FROM Play WHERE grade IS NOT NULL GROUP BY grade").fetchall())
    return [(g, found[g]) for g in order if found.get(g)]


# So many players are named to the database one by one; with more it counts for everybody in the log.
NAMED_MOST = 5000


def plays_by_player(con, rows_sql, check, days=30, week=7, now=None):
    """How much each player played: {guid: (name, plays over the last days, over the last week of them)}, those who did not left out. Named one by
    one, as each one's last days stand together in an index (PlayLog_board), where those of everybody are read from the table."""
    now = now or time.time()
    try:
        names = {int(r[0]): (r[1] or "").strip() for r in con.execute(rows_sql, (check,))}
        named = f" AND user_id IN ({', '.join(map(str, sorted(names)))})" if 0 < len(names) <= NAMED_MOST else ""
        return {r[0]: (names[r[0]], r[1], int(r[2])) for r in con.execute(
            f"SELECT user_id, COUNT(*), SUM(CASE WHEN played_at > ? THEN 1 ELSE 0 END) FROM PlayLog WHERE played_at > ?{named} GROUP BY user_id",
            (math.floor(now - week * DAY), math.floor(now - days * DAY))) if r[0] in names}
    except DB_ERRORS:
        return {}


def top_players(plays, limit=6):
    """Who played the most of plays_by_player(): [(guid, name, plays), ...]."""
    return [(guid, name, n) for guid, (name, n, _) in sorted(plays.items(), key=lambda one: (-one[1][1], one[0]))[:limit]]


def top_songs(con, chart_names, days=30, limit=6, now=None):
    """Which songs were played the most over the last days: [(title, plays), ...]. Charts of one song count together."""
    now = now or time.time()
    counts = collections.Counter()
    try:
        for pattern, n in con.execute("SELECT pattern_id, COUNT(*) FROM PlayLog WHERE played_at > ? GROUP BY pattern_id",
                                      (math.floor(now - days * DAY),)):
            title = chart_names.get(pattern, ("", ""))[0]
            if title:
                counts[title] += n
    except DB_ERRORS:
        pass
    return counts.most_common(limit)


def player_activity(con, days=14, now=None, only=None):
    """Per player: when they last played, plays in the last 30 days, and one count per day of the last days, oldest first.
    only: one player's alone (a guid), read through the play log's index of each player's plays (PlayLog_board)."""
    now = now or time.time()
    today = _local_day(now)
    out = collections.defaultdict(lambda: {"last": None, "recent": 0, "days": [0] * days})
    # One player's plays, or everyone's.
    who, whose = (" AND user_id = ?", (only,)) if only is not None else ("", ())
    try:
        # Whole seconds, as played_at holds them (PostgreSQL compares no fraction with a whole number's column).
        for guid, n in con.execute(f"SELECT user_id, COUNT(*) FROM PlayLog WHERE played_at > ?{who} GROUP BY user_id",
                                   (math.floor(now - 30 * DAY),) + whose):
            out[guid]["recent"] = n
        # By the day on this server's clock, counted by the database. One day more than asked for: a day reaches back
        # further than that many times 24 hours from now, up to a whole day.
        for guid, day, n in con.execute(
                f"SELECT user_id, {local_day(con, 'played_at')}, COUNT(*) FROM PlayLog WHERE played_at > ?{who} GROUP BY 1, 2",
                (math.floor(now - (days + 1) * DAY),) + whose):
            back = (today - datetime.date.fromisoformat(day)).days
            # (A play dated after today: a clock that was wrong then. It counts for the plays, not for a day here.)
            if 0 <= back < days:
                out[guid]["days"][days - 1 - back] = n
        for guid, at in con.execute(f"SELECT user_id, MAX(played_at) FROM PlayLog{' WHERE user_id = ?' if only is not None else ''} GROUP BY user_id", whose):
            out[guid]["last"] = at
    except DB_ERRORS:
        pass
    return out


def folder_size(path, device=None, seen=None, skip=()):
    """All the bytes under a folder (a file: its own); 0 if it is not there. The one count of a folder's bytes: the
    status page's disk figures and the backups' choice of compression both use it. As du -x counts them, with these:
    device, only what lies on that disk (os.stat's st_dev), so that a folder mounted from another disk inside this one,
    or one on another disk itself, is left out; seen, a set the files with more than one name are noted in, so that a
    file linked from two folders (a broadcast's piece in its stream and in its recording) counts once over all the calls
    that share it; skip, folders and files under path not to count (counted on their own)."""
    try:
        top = os.stat(path)
    except OSError:
        return 0
    if device is not None and top.st_dev != device:
        return 0
    left_out = {os.path.abspath(p) for p in skip}
    # A file named on its own (the database): its bytes, once.
    if not os.path.isdir(path):
        return _bytes_once(top, seen)
    total = 0
    for base, folders, names in os.walk(path):
        # Not into what is counted elsewhere, nor (with device) into a mount of another disk.
        folders[:] = [f for f in folders if os.path.abspath(os.path.join(base, f)) not in left_out
                      and (device is None or _on_device(os.path.join(base, f), device))]
        for name in names:
            full = os.path.join(base, name)
            if os.path.abspath(full) in left_out:
                continue
            try:
                # The link's own size for a symbolic link: what it points to is counted where it is, if it is ours.
                total += _bytes_once(os.lstat(full), seen)
            except OSError:
                pass
    return total


def _bytes_once(stat, seen):
    """A file's bytes, or 0 when another of its names was counted already (seen holds those with more than one)."""
    if seen is not None and stat.st_nlink > 1:
        key = (stat.st_dev, stat.st_ino)
        if key in seen:
            return 0
        seen.add(key)
    return stat.st_size


def _on_device(path, device):
    """True when path is on that disk (and not a link: os.walk does not follow those)."""
    try:
        return os.lstat(path).st_dev == device
    except OSError:
        return False


# ------------------------------------------------------------------------------------------- the request log

# Apache's combined format, as server/apache/opendmtq.conf writes it.
LINE = re.compile(r'^(?P<ip>\S+) \S+ \S+ \[(?P<when>[^\]]+)\] "(?P<req>[^"]*)" (?P<status>\d{3}) (?P<size>\S+)(?: "(?P<ref>[^"]*)" "(?P<ua>[^"]*)")?')
# How much of each of the two newest log files is read for a page: its tail. A busy day's log is larger (broadcast segments),
# and then the page says from when it counts (LogRows.cut).
READ_BYTES = 3_000_000


class LogRows(list):
    """The requests read from the log, oldest first; cut says that older ones were left out for the size."""
    cut = False


def kind_of(path):
    """What a request was for, in the words of the log page's filter."""
    if path.startswith(("/DMQ", "/api", "/accounts", "/members", "/product", "/apps", "/djmaxQ", "/score", "/static", "/www")):
        return "game"
    if path.startswith(("/patch", "/viewImg", "/thumbs")):
        return "files"
    if path == "/apk" or path.startswith("/apk?") or path == "/ca.crt":
        return "app"
    if path.startswith("/live") or path.startswith("/opendmtq/live"):
        return "live"
    # The admin pages, at their address and at the old one that leads there, and their API.
    if path.startswith(("/opendmtq/admin", "/admin", "/opendmtq/api")):
        return "admin"
    if path == "/" or path.startswith("/opendmtq"):
        return "site"
    return "other"


# How these pages name themselves when they ask the site for its stylesheet, fonts, icon and video player (assets.py): the
# Requests log then says what they are, not "Script or bot".
OWN_AGENT = "opendmtq-admin"


def device_of(ua):
    """The caller's kind of device in a word or two, for a person reading the list."""
    if not ua or ua == "-":
        return "–"
    # ./opendmtq check, walking the game's path with its own name.
    if ua == "opendmtq":
        return "Server check"
    # These pages, fetching the site's look for themselves.
    if ua == OWN_AGENT:
        return "Admin pages"
    if "Dalvik" in ua or "UnityPlayer" in ua or "okhttp" in ua:
        return "Game app"
    if re.search(r"bot|crawl|spider|curl|wget|python|scan|zgrab|masscan|Go-http", ua, re.I):
        return "Script or bot"
    browser = "Samsung Internet" if "SamsungBrowser" in ua else "KakaoTalk" if "KAKAOTALK" in ua else "Edge" if "Edg/" in ua else \
        "Chrome" if "Chrome" in ua else "Firefox" if "Firefox" in ua else "Safari" if "Safari" in ua else "Browser"
    system = "Android" if "Android" in ua else "iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Windows" if "Windows" in ua else \
        "Mac" if "Mac OS" in ua else "Linux" if "Linux" in ua else ""
    return f"{browser} ({system})" if system else browser


# What was read of each log file, kept between requests: the Logs page looks for new lines every few seconds, and a busy
# log is megabytes. Per file: its identity, its first bytes (a file written anew from the start is another file), how
# far it was read, the bytes of a line still being written, and the rows with the byte each began at.
_tails = {}
_tails_lock = threading.Lock()


def _blank_row(line):
    """A line in another format (an older log, a hand-edited one): shown as it is."""
    return {"ip": "", "at": 0, "time": "", "method": "", "path": line, "status": 0, "size": 0, "ref": "", "ua": "",
            "kind": "other", "device": "–", "line": line}


def _tail_rows(name):
    """One log file's newest READ_BYTES as [(byte offset, row)], oldest first, and whether its start was left out.
    Only what was written since the last call is read."""
    with open(name, "rb") as f:
        st = os.fstat(f.fileno())
        head = f.read(64)
        kept = _tails.get(name)
        if kept and kept["ino"] == st.st_ino and kept["head"] == head and kept["end"] <= st.st_size:
            # The same file, grown or as it was: the new bytes, after the unfinished line of last time.
            rows, frm, carry = list(kept["rows"]), kept["end"], kept["carry"]
            skip_first = False
        else:
            # Another file, or one written anew: its tail, whose first line may be cut.
            frm = max(0, st.st_size - READ_BYTES)
            rows, carry, skip_first = [], b"", frm > 0
        f.seek(frm)
        data = carry + f.read(max(0, st.st_size - frm))
    # Where data begins in the file: the carried bytes came just before frm.
    pos = frm - len(carry)
    # Whole lines only; the bytes after the last line break are carried to the next call.
    done = data.rfind(b"\n") + 1
    for raw in data[:done].splitlines(keepends=True):
        if skip_first:
            skip_first = False
        else:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            row = parse_line(line) or _blank_row(line)
            # Not the server's own health checks, and not what Apache writes for a connection that closed without
            # asking for anything (408 and no request line): neither is something anybody asked for.
            if not row["path"].startswith("/opendmtq/health.php") and row["path"] not in ("-", "- -"):
                rows.append((pos, row))
        pos += len(raw)
    # How far the file was read: the carried bytes come again with the next call's new ones, not from the file.
    end = frm + len(data) - len(carry)
    # The newest READ_BYTES of the file and no more, however long the page has been following it.
    first = max(0, end - READ_BYTES)
    if rows and rows[0][0] < first:
        rows = [r for r in rows if r[0] >= first]
    _tails[name] = {"ino": st.st_ino, "head": head, "end": end, "carry": data[done:], "rows": rows}
    return rows, first > 0


def read_log(folder):
    """The newest requests, oldest first, as dictionaries. rotatelogs -n 3 writes access.log, then .1, then .2, then
    access.log again, so the file being written can be any of them: the newest two by time, each one's tail."""
    path = os.path.join(folder, "access.log")
    files = [p for p in (path, path + ".1", path + ".2") if os.path.isfile(p)]
    rows = LogRows()
    rows.cut = len(files) > 2
    for name in sorted(files, key=os.path.getmtime)[-2:]:
        # One that cannot be read (just rotated away, or its rights changed) leaves the page working with the other.
        try:
            with _tails_lock:
                tail, cut = _tail_rows(name)
        except OSError:
            _tails.pop(name, None)
            continue
        rows.cut = rows.cut or cut
        rows.extend(row for _, row in tail)
    return rows


def parse_line(line):
    m = LINE.match(line)
    if not m:
        return None
    method, _, rest = m.group("req").partition(" ")
    path = rest.rsplit(" ", 1)[0] if rest else m.group("req")
    try:
        when = datetime.datetime.strptime(m.group("when"), "%d/%b/%Y:%H:%M:%S %z")
    except ValueError:
        return None
    size = m.group("size")
    return {"ip": m.group("ip"), "at": when.timestamp(), "time": when.strftime("%m-%d %H:%M:%S"), "method": method, "path": path,
            "status": int(m.group("status")), "size": int(size) if size.isdigit() else 0, "ref": m.group("ref") or "",
            "ua": m.group("ua") or "", "kind": kind_of(path), "device": device_of(m.group("ua") or ""), "line": line}


def status_class(status):
    return f"{status // 100}xx"


def wanted(row, q="", status="", kind=""):
    """Does a request pass the page's filters? status: 2xx, 3xx, 4xx, 5xx, or err for anything that went wrong."""
    if status == "err" and row["status"] < 400:
        return False
    if status and status != "err" and status_class(row["status"]) != status:
        return False
    if kind and row["kind"] != kind:
        return False
    return not q or q.lower() in row["line"].lower()


def by_hour(rows, hours=24, now=None):
    """Requests per hour over the last hours, oldest first: [(hour start, fine, failed), ...]. Scripts probing the
    server for files it does not have are not its failures (they end in 404 by the hundred): only 5xx and the game's and
    the app's own 4xx count as failed."""
    now = now or time.time()
    start = int(now // 3600 - hours + 1) * 3600
    fine, failed = [0] * hours, [0] * hours
    for r in rows:
        slot = int((r["at"] - start) // 3600)
        if 0 <= slot < hours:
            if r["status"] >= 500 or (r["status"] >= 400 and r["kind"] in ("game", "files", "app", "live")):
                failed[slot] += 1
            else:
                fine[slot] += 1
    return [(start + i * 3600, fine[i], failed[i]) for i in range(hours)]


def top(rows, key, limit=6):
    return collections.Counter(r[key] for r in rows).most_common(limit)


# What a page brings along by itself: a chart of what people ask for would otherwise be a list of the site's fonts.
STATIC_FILE = re.compile(r"\.(css|js|svg|png|jpe?g|gif|ico|woff2?|ts|m3u8|map)$")


def top_pages(rows, limit=6):
    """What was asked for the most: pages and the game's requests, each once whatever its query."""
    paths = (r["path"].split("?", 1)[0] for r in rows)
    return collections.Counter(p for p in paths if p != "-" and not STATIC_FILE.search(p)).most_common(limit)


# ------------------------------------------------------------------------------------------- what was changed here

# The record of changes keeps this many lines, the newest (AuditLog, in the server's database; two files of 256 KB beside it
# until 0.12.0, which the migrations copied in): about as many as those held.
AUDIT_KEEP = 5000

# The columns of a line of its own; anything else a line holds (a player's number, the values before and after) is its
# extra, as JSON.
AUDIT_FIELDS = ("at", "what", "target", "named", "who")


def audit_note(con, what, target="", named=True, who="", extra=None):
    """One line in the record of changes made in these pages, through con (a handle on the server's database). named: the
    target is in words as they are at this moment (lines from before that hold a number, looked up when shown). who: the
    account that made it, empty for what nobody signed in did (a failed sign-in). extra: more of the line's own fields (a
    player's number, the values before and after a change of their game state), which no line of the same kind lacks.
    The caller keeps it from getting in the way of the change itself (core.note_change)."""
    # What a column takes: the kind of change in 191 characters, who in 255 (their keys' lengths on every backend).
    extra = {k: v for k, v in (extra or {}).items() if k not in AUDIT_FIELDS}
    con.execute("INSERT INTO AuditLog (at, what, target, named, who, extra) VALUES (?, ?, ?, ?, ?, ?)",
                (int(time.time()), str(what)[:191], str(target or ""), 1 if named else 0, str(who or "")[:255],
                 json.dumps(extra, ensure_ascii=False) if extra else None))
    newest = con.insert_id()
    # The oldest past the newest AUDIT_KEEP go, every hundred lines (one statement each time: two, as MySQL refuses a
    # delete that reads its own table).
    if newest and newest % 100 == 0:
        con.execute("DELETE FROM AuditLog WHERE id <= ?", (newest - AUDIT_KEEP,))


def audit_read(con, limit=200):
    """The latest changes, newest first, each as the line it was ({at, what, target, named, who} and its extra's
    fields), read through con."""
    out = []
    for row in con.execute("SELECT at, what, target, named, who, extra FROM AuditLog ORDER BY id DESC LIMIT ?",
                           (int(limit),)).fetchall():
        line = {}
        # Its extra first, so that a line's own fields stand whatever the extra held.
        if row[5]:
            try:
                kept = json.loads(row[5])
                line.update(kept if isinstance(kept, dict) else {})
            except ValueError:
                pass
        line.update(at=row[0], what=row[1], target=row[2] or "", named=bool(row[3]), who=row[4] or "")
        out.append(line)
    return out
