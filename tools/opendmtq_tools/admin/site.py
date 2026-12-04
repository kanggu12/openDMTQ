"""What the players' site shows (server/portal), read the same way for the API (api.py): the songs the server serves, the
rankings, a chart's leaderboard, a player's page, the newest plays and records, who is on air and the past broadcasts.

Every query follows the portal's (lib.php, ranking_lib.php, songs.php, song.php, ranking.php, player.php, index.php,
live_lib.php): one row per player by PLAYER_ROWS (core.py, as PLAYER_ROWS in ranking_lib.php), the server's check account
left out, scores capped as SCORE_SQL caps them. Names are the site's, in English: a player without a name is "Player <n>"."""

import calendar
import datetime
import hashlib
import json
import math
import os
import time
import urllib.parse

from .. import songs
from . import core, recordings, song_pages
from .core import DB_ERRORS

# A stored score as the rankings sum it (SCORE_SQL in ranking_lib.php, the game's odq_sql_score()): rows saved before the
# game capped them, or restored from an old backup, can be forged and huge, and their sum would overflow.
SCORE_SQL = "MIN(MAX(p.score, 0), 2147483647)"

# One player's figures in Play, as columns of a query on Play p (PLAYER_FIGURES in ranking_lib.php). A comparison counted
# as SQLite sums one, 1 when it holds, 0 when it does not and nothing when it is unknown (a NULL mark): PostgreSQL has no
# sum of a comparison, so each is that CASE, which gives the same on every database.
PLAYER_FIGURES = f"""COUNT(p.pattern_id) AS charts, SUM({SCORE_SQL}) AS total,
                     SUM(CASE WHEN p.grade = 'S' THEN 1 WHEN p.grade <> 'S' THEN 0 END) AS s_count,
                     SUM(CASE WHEN p.isAllCombo = 'Y' THEN 1 WHEN p.isAllCombo <> 'Y' THEN 0 END) AS ac,
                     SUM(CASE WHEN p.isPerfectPlay = 'Y' THEN 1 WHEN p.isPerfectPlay <> 'Y' THEN 0 END) AS perfect,
                     AVG(MIN(MAX(p.judgement, 0), 1000)) AS avg_judgement"""

# Each player's total, from the index alone, only of players who have an account (PLAYER_TOTALS in ranking_lib.php).
PLAYER_TOTALS = f"""SELECT p.user_id, SUM({SCORE_SQL}) AS total FROM Play p
                     WHERE p.user_id IN (SELECT guid FROM ({core.PLAYER_ROWS}) AS r) GROUP BY p.user_id"""

# A best's columns, named: a network database's Play has a row number of its own (SQLite's is hidden), which no list
# wants (play_columns() in ranking_lib.php).
PLAY_COLUMNS = "pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys"


def play_columns(alias=""):
    """PLAY_COLUMNS of the table named alias in a statement ("" for none)."""
    return ", ".join(f"{alias}.{c}" if alias else c for c in PLAY_COLUMNS.split(", "))

# How many of each player's bests a keyboard play set (KEYS_BESTS in ranking_lib.php): from the index of the keyboard's bests
# alone (Play_keys, server/game/bin/setup-db.php).
KEYS_BESTS = "SELECT p.user_id, COUNT(*) AS n FROM Play p WHERE p.keys = 1 GROUP BY p.user_id"

# Whether anybody played with the keyboard in one month (from the first ? to before the second), as found: one look at the
# index of the keyboard's plays (PlayLog_keys), so that a month nobody played with the keyboard costs nothing more
# (KEYS_IN_MONTH in ranking_lib.php, which binds :since and :until by name).
KEYS_IN_MONTH = "SELECT EXISTS (SELECT 1 FROM PlayLog l WHERE l.keys = 1 AND l.played_at >= ? AND l.played_at < ?) AS found"

# For one month's board and the players asked for (a JSON list of guids, then the month from the second ? to before the
# third), how many of the charts it counts had a keyboard play as each one's best that month: the month's top score on the
# chart, the play that got there first (MONTH_KEYS in ranking_lib.php, which binds :players, :since and :until by name).
# One read of those players' plays of that month, from the index the board reads (PlayLog_board). odq:sqlite: json_each is
# SQLite's; month_keys() gives the other databases the guids in its place.
MONTH_KEYS = """SELECT best.user_id, COUNT(*) AS n FROM (
        SELECT l.user_id, l.keys, ROW_NUMBER() OVER (PARTITION BY l.user_id, l.pattern_id
                                                  ORDER BY MIN(MAX(l.score, 0), 2147483647) DESC, l.played_at, l.id) AS place
          FROM PlayLog l
         WHERE l.user_id IN (SELECT value FROM json_each(?)) AND l.played_at >= ? AND l.played_at < ?) best
     WHERE best.place = 1 AND best.keys = 1
     GROUP BY best.user_id"""

# The orders the rankings page has, by its tabs: total best score (the default), this month, S grades, perfect plays,
# charts played.
SORTS = ("total", "month", "s_count", "perfect", "charts")

# The difficulty's name, by the song list's signature code, as the game's chart screen calls them (songs.py's, which a
# song package's checks name its charts by too).
DIFFICULTIES = songs.DIFFICULTIES

# The grades, best first.
GRADES = ("S", "A", "B", "C", "D", "E", "F")

# What a player's page shows: their last 15 plays, their broadcasts' newest 4, and the last 12 weeks day by day.
RECENT_SHOWN, CASTS_SHOWN, WEEKS = 15, 4, 12

# A leaderboard's places, as a song's page lists them.
BOARD_SHOWN = 100

# A play older than this counts as over whatever the game said (LIVE_SONG_MAX in live_lib.php).
SONG_MAX = 1200

# The recordings a list goes through at most (live_past in lib.php).
PAST_SHOWN = 300

# Seconds since a stream's last upload after which it counts as stopped: its playlist ends (LIVE_STOPPED in live_lib.php).
LIVE_STOPPED = 30


def live_stopped(guid):
    """True when a stream that never said it ended has had no video for LIVE_STOPPED seconds (the phone went silent), as the
    live view notes its streams in the server's database (LiveSwitch.stream_at, stream_ended)."""
    try:
        with core.db() as con:
            return con.value("SELECT 1 FROM LiveSwitch WHERE guid = ? AND stream_ended IS NULL AND stream_at IS NOT NULL "
                             "AND stream_at <= ?", (int(guid), int(time.time()) - LIVE_STOPPED)) is not None
    except DB_ERRORS:
        return False


def player_name(nickname, guid):
    """A player's name as the site shows it: their own, or "Player <n>" until one is set."""
    return nickname if (nickname or "").strip() else f"Player {int(guid)}"


def song_title(song):
    """A song's name as the site shows it."""
    return (song.get("full_name") or "").strip() or song.get("name", "")


def difficulty_name(signature):
    """The game's name for a chart's difficulty."""
    return DIFFICULTIES.get(signature, f"Type {signature}")


def chart_label(line, difficulty, signature):
    """A chart as the game's mode select names it: 2LINE Hard 5 (the song list's line codes 3, 4 and 5 are 2, 3 and 4 LINE)."""
    return f"{int(line) - 1}LINE {difficulty_name(int(signature))} {int(difficulty)}"


def jacket(song):
    """A song's picture on the server's address: the small web copy when there is one, else the game's own."""
    name = os.path.basename(song.get("name", ""))
    if os.path.isfile(os.path.join(songs.CUSTOM, "thumbs", name + ".jpg")):
        return "/thumbs/" + urllib.parse.quote(song.get("name", ""), safe="") + ".jpg"
    return "/viewImg/eye/" + urllib.parse.quote(song.get("name", ""), safe="") + ".png"


def jacket_file(song):
    """The file jacket()'s address hands out, for the admin pages on a port of their own; None where the song has no picture."""
    # (The name alone: it is a part of a path here.)
    name = os.path.basename(song.get("name", ""))
    eye = os.path.join(songs.content_web(), "viewImg", "eye")
    for path in (os.path.join(songs.CUSTOM, "thumbs", name + ".jpg"), os.path.join(songs.CUSTOM, "web", "viewImg", "eye", name + ".png"), os.path.join(eye, name + ".png")):
        if name and os.path.isfile(path):
            return path
    return None


def accuracy(judgement):
    """The game's per-mille judgement (an average of them need not be whole) as a percentage to the tenth, the half
    rounded up, as the site shows it (accuracy() in server/portal/lib.php): 967.53 is 96.8. None for none (no plays)."""
    if judgement is None:
        return None
    # In whole per-mille, a tenth of a percent each: Python's round() would take a half to the even tenth, the site up.
    return math.floor(float(judgement) + 0.5) / 10


def song_list():
    """The songs the server serves, hidden ones included (the site leaves those out of its lists)."""
    return song_pages.served_song_list()


def songs_by_id(songs=None):
    """Songs by their id; of songs (song_list()'s, read once by the caller) when given."""
    return {int(s["song_id"]): s for s in (song_list() if songs is None else songs) if "song_id" in s}


def chart_map(songs=None):
    """pattern id -> (song id, line, difficulty, signature), from the list the server serves (songs, when the caller read
    it already)."""
    return {int(p["pattern_id"]): (int(s["song_id"]), int(p["line"]), int(p["difficulty"]), int(p["signature"]))
            for s in (song_list() if songs is None else songs) for p in s.get("song_patterns", [])}


def chart_info(pattern, charts=None, by_id=None):
    """A chart by its pattern id: {chart, song (id), title, chart_name (its words)}; the song's fields are None for a chart
    the server does not list."""
    charts = chart_map() if charts is None else charts
    by_id = songs_by_id() if by_id is None else by_id
    sid, line, diff, sig = charts.get(int(pattern), (0, 0, 0, 0))
    song = by_id.get(sid)
    return {"chart": int(pattern), "song": sid if song else None, "title": song_title(song) if song else None,
            "chart_name": chart_label(line, diff, sig) if song else None}


def has_playlog(con):
    """True when the play log is there (the migrations make it before any part starts): the layer's catalogue on every
    backend (has_playlog() in lib.php)."""
    return con.table_exists("PlayLog")


def keys_counts(con, sql, args=()):
    """Players' counts by guid from KEYS_BESTS or MONTH_KEYS, players with none left out. None at all in a database the game
    server has not brought up to date (the admin service can be up first after an upgrade): it has no keyboard's column, and
    every play there is one by touch."""
    try:
        return {int(r[0]): int(r[1]) for r in con.execute(sql, args).fetchall()}
    except DB_ERRORS:
        return {}


def keys_bests(con):
    """How many of each player's bests a keyboard play set, by guid (KEYS_BESTS)."""
    return keys_counts(con, KEYS_BESTS)


def _dialect(con):
    """Which database con speaks to: the data layer's says it, a plain sqlite3 connection is SQLite's."""
    return getattr(con, "dialect", "sqlite")


def month_keys(con, since, until, players):
    """How many of the charts of each player's month (from since to before until) had a keyboard play as its best, by guid
    (MONTH_KEYS), for players alone: the guids a list shows of that month's board (a month before shows its first three),
    whose plays are the only ones read. A month nobody played with the keyboard costs one look (KEYS_IN_MONTH)."""
    # Nobody to count: nothing to read.
    if not players:
        return {}
    try:
        # A month nobody played with the keyboard: that one look, and nothing more is read. (Not on MySQL and MariaDB: month_keys() in
        # ranking_lib.php says why.)
        if _dialect(con) not in ("mysql", "mariadb") and not con.execute(KEYS_IN_MONTH, (since, until)).fetchone()[0]:
            return {}
    except DB_ERRORS:
        # A database that cannot say: every play counts as one by touch.
        return {}
    # Each player's count from their plays of the month alone: on SQLite the players as a JSON list of their guids
    # (json_each), elsewhere, which has no json_each, the guids in the statement in its place, whole numbers only
    # (month_keys_sql() in ranking_lib.php).
    if _dialect(con) == "sqlite":
        # odq:sqlite: the players as json_each reads them.
        return keys_counts(con, MONTH_KEYS, (json.dumps([int(p) for p in players]), since, until))
    listed = ", ".join(str(int(p)) for p in players)
    # odq:sqlite: the piece of SQLite's text that the guids take the place of (the statement that runs has none of it).
    return keys_counts(con, MONTH_KEYS.replace("SELECT value FROM json_each(?)", listed), (since, until))


def _figures(row, keys=0):
    """A player's figures as the API says them; keys: how many of their bests a keyboard play set."""
    return {"id": int(row["id"]), "name": player_name(row["nickname"], row["id"]), "charts": int(row["charts"] or 0),
            "total": int(row["total"] or 0), "s_count": int(row["s_count"] or 0), "all_combos": int(row["ac"] or 0),
            "perfect_plays": int(row["perfect"] or 0),
            # None with no plays: the site shows a dash there, not 0.0%.
            "accuracy": accuracy(row["avg_judgement"]) if int(row["charts"] or 0) else None,
            # The site's keyboard mark beside their total, with this number in its words.
            "keys_charts": keys}


def players(con):
    """Every player with the rankings' figures, best total first, the older account first on a tie; rank among those
    who played (players() in lib.php), and how many of their bests a keyboard play set."""
    figures = {int(r["user_id"]): r for r in con.execute(f"SELECT p.user_id, {PLAYER_FIGURES} FROM Play p GROUP BY p.user_id").fetchall()
               if r["user_id"] is not None}
    keys = keys_bests(con)
    rows = []
    for r in con.execute(core.PLAYER_ROWS, (core.CHECK_UDID,)).fetchall():
        f = figures.get(int(r["guid"]))
        rows.append(_figures({"id": r["guid"], "nickname": r["nickname"], "charts": f["charts"] if f else 0, "total": f["total"] if f else 0,
                              "s_count": f["s_count"] if f else 0, "ac": f["ac"] if f else 0, "perfect": f["perfect"] if f else 0,
                              "avg_judgement": f["avg_judgement"] if f else 0}, keys.get(int(r["guid"]), 0)))
    rows.sort(key=lambda p: (-p["total"], p["id"]))
    rank = 0
    for p in rows:
        if p["charts"] > 0:
            rank += 1
            p["rank"] = rank
        else:
            p["rank"] = None
    return rows


def month_start(back=0):
    """Where a month's rankings begin, back months ago (-1: the next): the first of the month at midnight UTC, as the game
    counts down to it."""
    now = datetime.datetime.now(datetime.timezone.utc)
    month, year = now.month - back, now.year
    while month < 1:
        month, year = month + 12, year - 1
    while month > 12:
        month, year = month - 12, year + 1
    return calendar.timegm((year, month, 1, 0, 0, 0))


def month_players(con, since, until, shown=None):
    """The players of one month, best first, as the game ranks them: the sum of each one's best score per chart in that
    month from the play log, the older account first on a tie (month_players() in ranking_lib.php, the game's odq_month_board()),
    and how many of those charts had a keyboard play as that month's best. The first shown of them only when a list shows
    no more (None: all of them)."""
    named = ""
    if _dialect(con) != "sqlite":
        # A network database reads each player's month from the index that holds all a month needs where they are named, as the game's own board
        # has them (odq_month_board_players() in ranking.php says why); not for more players than a statement should name.
        guids = [int(r["guid"]) for r in con.execute(core.PLAYER_ROWS, (core.CHECK_UDID,))]
        named = f" AND l.user_id IN ({', '.join(map(str, guids))})" if 0 < len(guids) <= 5000 else ""
    rows = con.execute(
        f"""SELECT m.guid AS id, m.nickname, b.score, b.charts FROM (
                SELECT guid, SUM(best) AS score, COUNT(*) AS charts FROM (
                    SELECT l.user_id AS guid, MAX(MIN(MAX(l.score, 0), 2147483647)) AS best FROM PlayLog l
                     WHERE l.played_at >= ? AND l.played_at < ?{named} GROUP BY l.user_id, l.pattern_id) AS chart_best
                 GROUP BY guid) b
              JOIN ({core.PLAYER_ROWS}) m ON m.guid = b.guid
             ORDER BY b.score DESC, m.guid ASC""", (since, until, core.CHECK_UDID)).fetchall()
    # Only those the list shows: what follows is worked out for them alone.
    if shown is not None:
        rows = rows[:shown]
    # How many of the charts each one's score counts had a keyboard play as that month's best, from their own plays alone.
    keys = month_keys(con, since, until, [int(r["id"]) for r in rows])
    return [{"id": int(r["id"]), "name": player_name(r["nickname"], r["id"]), "score": int(r["score"]), "charts": int(r["charts"]),
             "keys_charts": keys.get(int(r["id"]), 0)} for r in rows]


def rankings(con, sort):
    """The rankings page for one of its tabs (SORTS): the players in its order, only those with some of what is ranked,
    each with their place. This month also says when it starts anew and the first three of the months before."""
    if sort == "month":
        playlog = has_playlog(con)
        listed = month_players(con, month_start(), 2 ** 63 - 1) if playlog else []
        past = []
        for back in range(1, 7):
            # Its first three alone: their marks are worked out from their own plays of that month.
            top = month_players(con, month_start(back), month_start(back - 1), 3) if playlog else []
            if top:
                start = datetime.datetime.fromtimestamp(month_start(back), datetime.timezone.utc)
                past.append({"month": start.strftime("%Y-%m"), "start": month_start(back), "end": month_start(back - 1), "top": top})
        for place, p in enumerate(listed, 1):
            p["place"] = place
        return {"sort": sort, "items": listed, "starts_anew": month_start(-1), "past_months": past}
    everyone = [p for p in players(con) if p["charts"] > 0]
    key = {"total": "total", "s_count": "s_count", "perfect": "perfect_plays", "charts": "charts"}[sort]
    # Then by total, then the older account first, as on every other page.
    everyone.sort(key=lambda p: (-p[key], -p["total"], p["id"]))
    listed = [p for p in everyone if p[key] > 0]
    for place, p in enumerate(listed, 1):
        p["place"] = place
    return {"sort": sort, "items": listed}


def player_figures(con, guid):
    """One player as players() has them, rank included, or None for somebody who is no player (player_figures() in
    lib.php)."""
    row = con.execute(
        f"""SELECT m.guid AS id, m.nickname, COALESCE(a.charts, 0) AS charts, COALESCE(a.total, 0) AS total,
                   COALESCE(a.s_count, 0) AS s_count, COALESCE(a.ac, 0) AS ac, COALESCE(a.perfect, 0) AS perfect,
                   COALESCE(a.avg_judgement, 0) AS avg_judgement
              FROM ({core.PLAYER_ROWS}) m
              LEFT JOIN (SELECT p.user_id, {PLAYER_FIGURES} FROM Play p WHERE p.user_id = ? GROUP BY p.user_id) a
                ON a.user_id = m.guid
             WHERE m.guid = ?""", (core.CHECK_UDID, guid, guid)).fetchone()
    if not row:
        return None
    out = _figures(row, keys_bests(con).get(int(guid), 0))
    out["rank"] = None
    if out["charts"] > 0:
        # Those ahead of them: a higher total, or the same total and a lower id.
        ahead = con.execute(f"SELECT COUNT(*) FROM ({PLAYER_TOTALS}) AS t WHERE total > ? OR (total = ? AND user_id < ?)",
                            (core.CHECK_UDID, out["total"], out["total"], guid)).fetchone()[0]
        out["rank"] = int(ahead) + 1
    return out


def _play(row, charts, by_id):
    """A play from the play log as the site lists it, with whether it was played with the keyboard."""
    return dict(chart_info(row["pattern_id"], charts, by_id), score=int(row["score"] or 0), grade=row["grade"],
                accuracy=accuracy(row["judgement"]), new_record=bool(row["is_record"]), keys=core.by_keys(row),
                at=int(row["played_at"] or 0))


def player_page(con, guid):
    """A player's page (player.php): their figures and rank, their best records' grades and marks, the last weeks day by
    day, their records by level, their last plays and their newest broadcasts. None for somebody who is no player."""
    me = player_figures(con, guid)
    if not me:
        return None
    charts, by_id = chart_map(), songs_by_id()
    # Equal scores in SQLite's order, by chart, on every backend (player.php).
    best = con.execute(f"SELECT {PLAY_COLUMNS} FROM Play WHERE user_id = ? ORDER BY score DESC, pattern_id ASC", (guid,)).fetchall()
    playlog = has_playlog(con)
    recent = [_play(r, charts, by_id) for r in con.execute(
        "SELECT * FROM PlayLog WHERE user_id = ? ORDER BY played_at DESC, id DESC LIMIT ?", (guid, RECENT_SHOWN)).fetchall()] if playlog else []
    grades = {}
    for r in best:
        grades[r["grade"]] = grades.get(r["grade"], 0) + 1
    # The last weeks, a column per week from Monday, as the page's grid: plays per day on this server's clock.
    today = datetime.date.today()
    first = today - datetime.timedelta(days=today.weekday()) - datetime.timedelta(weeks=WEEKS - 1)
    since = int(time.mktime(first.timetuple()))
    days = {}
    if playlog:
        for (at,) in con.execute("SELECT played_at FROM PlayLog WHERE user_id = ? AND played_at >= ?", (guid, since)).fetchall():
            day = datetime.date.fromtimestamp(int(at)).isoformat()
            days[day] = days.get(day, 0) + 1
    # Their records by the chart's level, out of all the charts of that level the server's songs have. Only the songs
    # players can see, as the site counts them (player.php): a song the owner hid is in neither number, or a level could
    # say more records than charts.
    listed = {sid for sid, song in by_id.items() if song.get("hidden_yn", "N") != "Y"}
    levels = {}
    for sid, _line, diff, _sig in charts.values():
        if sid in listed and diff > 0:
            levels.setdefault(diff, {"level": diff, "charts": 0, "records": 0, "grades": {}})["charts"] += 1
    for r in best:
        sid, _line, diff, _sig = charts.get(int(r["pattern_id"] or 0), (0, 0, 0, 0))
        if sid in listed and diff in levels:
            levels[diff]["records"] += 1
            levels[diff]["grades"][r["grade"]] = levels[diff]["grades"].get(r["grade"], 0) + 1
    casts = [x for x in live_past(con) if x["player"] == guid][:CASTS_SHOWN]
    return dict(me, grades={g: grades[g] for g in GRADES if grades.get(g)}, records=len(best), recent=recent,
                activity={"since": first.isoformat(), "days": days}, levels=[levels[k] for k in sorted(levels)], broadcasts=casts)


def player_records(con, guid):
    """A player's best records, best score first, each with when it was set (the newest play that set a record on its
    chart; None for records older than the play log) and whether the play that set it was played with the keyboard. None
    for somebody who is no player."""
    if not player_figures(con, guid):
        return None
    charts, by_id = chart_map(), songs_by_id()
    set_at = {}
    if has_playlog(con):
        set_at = {int(r[0]): int(r[1]) for r in con.execute(
            "SELECT pattern_id, MAX(played_at) FROM PlayLog WHERE user_id = ? AND is_record = 1 GROUP BY pattern_id", (guid,)).fetchall()}
    # Equal scores in SQLite's order, by chart, on every backend (me_lib.php).
    return [dict(chart_info(r["pattern_id"], charts, by_id), score=int(r["score"] or 0), grade=r["grade"],
                 all_combo=r["isAllCombo"] == "Y", perfect_play=r["isPerfectPlay"] == "Y", accuracy=accuracy(r["judgement"]),
                 keys=core.by_keys(r), set_at=set_at.get(int(r["pattern_id"] or 0)))
            for r in con.execute(f"SELECT {PLAY_COLUMNS} FROM Play WHERE user_id = ? ORDER BY score DESC, pattern_id ASC",
                                 (guid,)).fetchall()]


def song_records(con):
    """Records per song (players with a record on its charts, counted by player as the site counts them)."""
    charts = chart_map()
    out = {}
    for pattern, n in con.execute(f"SELECT p.pattern_id, COUNT(*) FROM Play p WHERE p.user_id IN (SELECT guid FROM ({core.PLAYER_ROWS}) AS r) GROUP BY p.pattern_id",
                                  (core.CHECK_UDID,)).fetchall():
        sid = charts.get(int(pattern or 0), (0,))[0]
        out[sid] = out.get(sid, 0) + int(n)
    return out


def _song(song, records=None):
    """A song as the site's song list has it."""
    out = {"id": int(song["song_id"]), "name": song.get("name", ""), "title": song_title(song), "artist": song.get("artist_name", ""),
           "genre": song.get("genre", ""), "jacket": jacket(song), "hidden": song.get("hidden_yn", "N") == "Y"}
    if records is not None:
        out["records"] = records
    return out


def song_page_list(con):
    """The site's song list (songs.php): every song players can see, by title as the site sorts it, with how many records
    its charts have. con may be None (no database): no counts then."""
    counts = song_records(con) if con is not None else {}
    listed = [s for s in song_list() if s.get("hidden_yn", "N") != "Y"]
    # As strcasecmp sorts them: letter case aside, byte by byte.
    listed.sort(key=lambda s: song_title(s).encode("utf-8").lower())
    return [_song(s, counts.get(int(s["song_id"]), 0) if con is not None else None) for s in listed]


def song_page(con, song_id):
    """One song's page (song.php): the song, with every chart in the game's order (lines, then the difficulty's kind, then
    its level) and how many records each has. None for a song the server does not list."""
    song = songs_by_id().get(song_id)
    if not song:
        return None
    patterns = sorted(song.get("song_patterns", []), key=lambda p: (p["line"], p["signature"], p["difficulty"]))
    ids = [int(p["pattern_id"]) for p in patterns]
    counts = {}
    if ids:
        marks = ",".join("?" * len(ids))
        counts = {int(r[0]): int(r[1]) for r in con.execute(
            f"SELECT p.pattern_id, COUNT(*) FROM Play p JOIN ({core.PLAYER_ROWS}) m ON m.guid = p.user_id WHERE p.pattern_id IN ({marks}) GROUP BY p.pattern_id",
            [core.CHECK_UDID] + ids).fetchall()}
    return {"song": _song(song), "credits": {k: song.get(k, "") for k in ("composed_by", "singer", "feat_by", "arranged_by", "visualized_by")},
            "charts": [{"chart": int(p["pattern_id"]), "line": int(p["line"]) - 1, "difficulty": difficulty_name(int(p["signature"])),
                        "level": int(p["difficulty"]), "chart_name": chart_label(p["line"], p["difficulty"], p["signature"]),
                        "records": counts.get(int(p["pattern_id"]), 0)} for p in patterns]}


def board(con, pattern):
    """A chart's leaderboard (song.php): the best 100, by score, then accuracy, then the older account, each with whether
    the play that set it was played with the keyboard. None for a chart the server does not list."""
    info = chart_info(pattern)
    if info["song"] is None:
        return None
    rows = con.execute(
        f"""SELECT {play_columns('p')}, m.nickname, m.guid AS mid FROM Play p JOIN ({core.PLAYER_ROWS}) m ON m.guid = p.user_id
             WHERE p.pattern_id = ? ORDER BY p.score DESC, p.judgement DESC, p.user_id ASC LIMIT ?""",
        (core.CHECK_UDID, pattern, BOARD_SHOWN)).fetchall()
    items = [{"place": i, "player": int(r["mid"]), "name": player_name(r["nickname"], r["mid"]), "score": int(r["score"] or 0),
              "grade": r["grade"], "all_combo": r["isAllCombo"] == "Y", "perfect_play": r["isPerfectPlay"] == "Y",
              "accuracy": accuracy(r["judgement"]), "keys": core.by_keys(r)} for i, r in enumerate(rows, 1)]
    return dict(info, items=items)


def top_players(con, limit):
    """The best players who have played, in the order of the rankings: id, name, total and how many of their bests a
    keyboard play set (top_players() in lib.php, as the home page lists them)."""
    rows = con.execute(f"""SELECT m.guid AS id, m.nickname, a.total FROM ({PLAYER_TOTALS}) a JOIN ({core.PLAYER_ROWS}) m ON m.guid = a.user_id
                            ORDER BY a.total DESC, m.guid ASC LIMIT ?""", (core.CHECK_UDID, core.CHECK_UDID, limit)).fetchall()
    keys = keys_bests(con)
    return [{"id": int(r["id"]), "name": player_name(r["nickname"], r["id"]), "total": int(r["total"] or 0),
             "keys_charts": keys.get(int(r["id"]), 0)} for r in rows]


def recent_plays(con, limit, records_only=False, player=None):
    """The newest plays, newest first; with records_only the newest new records, each with the player's best before it (as
    the home page lists them). player: one player's only."""
    if not has_playlog(con):
        return []
    charts, by_id = chart_map(), songs_by_id()
    # A condition that always holds as the first: a comparison, since PostgreSQL takes no number for a truth.
    where, args = ["1 = 1"], [core.CHECK_UDID]
    if records_only:
        where.append("l.is_record = 1")
    if player is not None:
        where.append("l.user_id = ?")
        args.append(player)
    rows = con.execute(
        f"""SELECT l.*, m.nickname, m.guid AS mid,
                   (SELECT MAX(p.score) FROM PlayLog p WHERE p.user_id = l.user_id AND p.pattern_id = l.pattern_id
                     AND (p.played_at < l.played_at OR (p.played_at = l.played_at AND p.id < l.id))) AS before
              FROM PlayLog l JOIN ({core.PLAYER_ROWS}) m ON m.guid = l.user_id
             WHERE {" AND ".join(where)} ORDER BY l.played_at DESC, l.id DESC LIMIT ?""", args + [limit]).fetchall()
    return [dict(_play(r, charts, by_id), player=int(r["mid"]), name=player_name(r["nickname"], r["mid"]),
                 best_before=int(r["before"]) if r["before"] is not None else None) for r in rows]


def live_now(con):
    """Who is on air now, as the site's cards show them (live_cards() in lib.php): the switch on and video coming in, with
    what they are doing (a song and its chart while in one) and for how long the broadcast has run (seconds). Nobody while
    broadcasts are off for the server."""
    if not recordings.live_settings()["on"]:
        return []
    try:
        # Whose video is coming in, in the same look (recordings.ON_AIR, as the live view notes it in the database).
        rows = con.execute(f"""SELECT l.guid, l.playing, l.pattern_id, l.play_at, m.nickname,
                                      CASE WHEN {recordings.on_air_sql('l')} THEN 1 ELSE 0 END AS on_air
                                 FROM LiveSwitch l JOIN ({core.PLAYER_ROWS}) m ON m.guid = l.guid
                                WHERE l.live = 1 ORDER BY l.guid""", (recordings.on_air_since(), core.CHECK_UDID)).fetchall()
    except DB_ERRORS:
        # A database that cannot be read: nobody is on air.
        return []
    # The song list read once, and only for a player on air in a song: a look with nobody in one (the webhooks' loop, every
    # few seconds) reads no file.
    charts = by_id = None
    out = []
    for r in rows:
        guid = int(r["guid"])
        if not r["on_air"]:
            continue
        song = chart = None
        if r["playing"] and time.time() - int(r["play_at"] or 0) < SONG_MAX:
            if charts is None:
                songs = song_list()
                charts, by_id = chart_map(songs), songs_by_id(songs)
            info = chart_info(r["pattern_id"] or 0, charts, by_id)
            song, chart = info["title"], info["chart_name"]
        # How long it has run: from the recording it goes into (live_rec_current() in live_lib.php), none of the live view's
        # own files.
        began = live_rec_current(guid)
        out.append({"player": guid, "name": player_name(r["nickname"], guid), "song": song, "chart": chart,
                    "seconds": max(1, int(time.time()) - began) if began else 0})
    return out


def live_rec_current(guid):
    """The recording a player's broadcast goes into now, by its id (the moment it began; the newest of theirs still open),
    or 0 for none: from the recordings' folders, which the live view and the admin pages share (live_rec_current() in
    live_lib.php)."""
    ids = [rec["id"] for rec in recordings.rec_player(guid) if rec["open"]]
    return max(ids) if ids else 0


def live_past(con):
    """The recordings players may watch, newest first (live_past() in lib.php): closed and not hidden, each with its
    player, start, length and songs (the moment each begins, in seconds from the start; -1 for an older recording that
    did not note it). None while broadcasts are off for the server, as the site shows none."""
    if not recordings.live_settings()["on"]:
        return []
    names = {int(r["guid"]): r["nickname"] for r in con.execute(core.PLAYER_ROWS, (core.CHECK_UDID,)).fetchall()}
    jackets = {song_title(s): jacket(s) for s in song_list()}
    out = []
    for r in [r for r in recordings.rec_all() if not r["open"] and not r["hidden"]][:PAST_SHOWN]:
        started = int(r.get("started") or r["id"])
        listed = [{"title": str(s.get("title", "")), "chart": str(s.get("chart", "")),
                   "at": max(0, int(s["at"]) - started) if "at" in s else -1, "jacket": jackets.get(str(s.get("title", "")))}
                  for s in r.get("songs", []) if isinstance(s, dict)]
        out.append({"key": f"{r['guid']}-{r['id']}", "player": int(r["guid"]), "name": player_name(names.get(int(r["guid"]), ""), r["guid"]),
                    "started": started, "seconds": int(int(r.get("duration_ms") or 0) / 1000 + 0.5), "songs": listed})
    return out


def past_rev(past):
    """What a list of recordings (live_past()) is, in sixteen letters, as the site's live page compares it (live.php?list=1,
    live_past_rev_of() in lib.php): the first 16 hex digits of the SHA-256 of their keys in order, joined by commas. It
    changes when one ends, is hidden, shown again or deleted: the live page asks for the list itself only then."""
    return hashlib.sha256(",".join(r["key"] for r in past).encode()).hexdigest()[:16]


def home(con):
    """The home page (index.php): the app on offer for this address, the best players (8), the newest records (as many as
    sit well beside them), who is on air and the newest recordings."""
    top = top_players(con, 8)
    shown = max(3, min(6, int(len(top) * 0.8 + 0.5)))
    try:
        with open(os.path.join(core.APK, "out", "latest.json"), encoding="utf-8") as f:
            apk = json.load(f)
        apk = apk if isinstance(apk, dict) and os.path.isfile(os.path.join(core.APK, "out", os.path.basename(str(apk.get("file", ""))))) else None
    except (OSError, ValueError):
        apk = None
    app_info = {"file": apk.get("file"), "host": apk.get("host"), "built_at": apk.get("built_at"), "size": apk.get("size"),
                "for_this_address": apk.get("host") == core.PUBLIC_HOST} if apk else None
    return {"app": app_info, "top": top, "records": recent_plays(con, shown, records_only=True), "live": live_now(con),
            "past": live_past(con)[:4]}
