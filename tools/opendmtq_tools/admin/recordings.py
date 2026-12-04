"""Live broadcasts and their page: the server's switch and settings, each player's switch, what is on air, the
recordings' limits and the files."""

import datetime
import json
import os
import re
import secrets
import shutil
import time

from flask import abort, flash, redirect, render_template, request, send_file, url_for

from . import core, players, status
from .core import DB_ERRORS, Refused, app, BASE, changed, db, t

# The live view (LiveSwitch, the schema's table): the owner's switch per player, the phone's upload key, the notice
# waiting to be shown (a key of TOASTS in server/game/live/state.php, which words it) with its number (higher for each new
# notice, so that the player can tell a new one from one it showed), the last change of the maintenance notice they were
# told of, whether the player is in a song, and when their stream last stored a segment and when the phone ended it
# (stream_at, stream_ended: the live view writes them, server/portal/live_lib.php live_stream_note()).

# The notices, by what changed for a player (server/game/live/state.php words them): their own switch flipped while
# broadcasts are on for the server ("on", "off"), or while they are off ("wait", "held"); the server's switch turned on
# ("on") or off ("end") under a player whose own switch is on. "off" is "off_unrecorded" where the broadcast left nothing
# to watch again (live_set).
NOTICE_OWN = {(True, True): "on", (True, False): "off", (False, True): "wait", (False, False): "held"}


# Recordings of live broadcasts, and the limits the server keeps them to (LIVE_REC_* in
# server/portal/live_lib.php, which closes them and enforces the limits; this file lists, hides and
# deletes them and sets the limits). The limits are LiveSetting's rows rec_cap_gb and rec_days (live-rec/limits.json
# until 0.12.0, which the migrations copied in), which the live view reads.
REC_LIMITS_DEFAULT = {"cap_gb": 20, "days": 30}
# Each limit's row in LiveSetting.
REC_LIMIT_ROWS = {"cap_gb": "rec_cap_gb", "days": "rec_days"}

# Seconds since a stream's last upload under which it counts as live now (LIVE_LISTED in
# server/portal/live_lib.php).
LIVE_LISTED = 15

# The owner's settings for broadcasts as a whole, a row each in the game database (live_settings() in
# server/portal/live_lib.php reads them for the phones, the PCs and the site): "on" ("1" or "0": broadcasts at all),
# "new_players" ("1" or "0": a new player's switch starts on; no row: as LIVE_DEFAULT says) and "quality" (a key of
# LIVE_PRESETS). In the database they go wherever it goes: its replica on Kubernetes, and every backup (a restore keeps
# today's).
# What a stream may be, by name, within what the phones' encoders take (LIVE_QUALITY in live_lib.php: the tests compare
# the two). The segment is SEGMENT seconds whatever the quality.
LIVE_PRESETS = {
    "light": {"height": 480, "fps": 30, "bitrate": 1000000},
    "standard": {"height": 720, "fps": 30, "bitrate": 2000000},
    "smooth": {"height": 720, "fps": 60, "bitrate": 4000000},
    "sharp": {"height": 1080, "fps": 60, "bitrate": 8000000},
}
QUALITY_DEFAULT = "standard"
# Each quality's name on the page, in the page's language.
QUALITY_WORDS = {"light": "live.q_light", "standard": "live.q_standard", "smooth": "live.q_smooth", "sharp": "live.q_sharp"}
# The transport stream's own share of a segment, about.
TS_OVERHEAD = 1.06
# A segment's length in seconds, the same for every quality (LIVE_SEGMENT in live_lib.php: the tests compare the two).
SEGMENT = 2


def audio_bitrate(quality):
    """The sound that goes with a quality's picture, in bits a second (sound_bitrate in arm32/src/live_sound.h: the tests
    compare the two)."""
    return 192000 if LIVE_PRESETS[quality]["bitrate"] >= 2000000 else 128000


def per_hour(quality):
    """The bytes an hour of broadcast takes at a quality: its picture and sound, with the transport stream's share."""
    return int((LIVE_PRESETS[quality]["bitrate"] + audio_bitrate(quality)) * TS_OVERHEAD * 3600 / 8)


def viewer_bits(quality):
    """What each viewer's connection takes at a quality, in bits a second: its picture and sound, with the transport
    stream's share."""
    return int((LIVE_PRESETS[quality]["bitrate"] + audio_bitrate(quality)) * TS_OVERHEAD)


def quality_costs():
    """Each quality with what it costs, in LIVE_PRESETS' order, for the Recordings page and the API alike: its key, height,
    fps and bitrate, the segment's length (segment, seconds), the disk an hour recorded takes (hour_bytes) and each
    viewer's connection (viewer_bits, bits a second)."""
    return [{"key": key, **values, "segment": SEGMENT, "hour_bytes": per_hour(key), "viewer_bits": viewer_bits(key)}
            for key, values in LIVE_PRESETS.items()]


def used_before(con):
    """True when a server whose settings say nothing yet already broadcast: LIVE_DEFAULT=on, or a player's switch on
    (live_used_before() in live_lib.php decides the same)."""
    if os.environ.get("LIVE_DEFAULT") == "on":
        return True
    try:
        return con.execute("SELECT COUNT(*) FROM LiveSwitch WHERE live = 1").fetchone()[0] > 0
    except DB_ERRORS:
        if getattr(con, "in_transaction", False):
            # Inside the settings' change the look must be made: its error ends the change.
            raise
        # No switches to look at: a new server.
        return False


def setting_rows(con):
    """The settings' rows as {name: value}."""
    return {name: value for name, value in con.execute("SELECT name, value FROM LiveSetting").fetchall()}


def write_settings(con, values):
    """Rows for the settings given ({"on": True, "quality": "sharp"}, ...), each as its text, over what was there."""
    text = {k: (("1" if v else "0") if isinstance(v, bool) else str(v)) for k, v in values.items()}
    con.executemany("INSERT INTO LiveSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                    sorted(text.items()))


def settings_from(rows):
    """The settings the rows say: {"on", "new_players", "quality"}. No row for new players: as LIVE_DEFAULT says (as the
    server reads it); a quality there is not: the default one."""
    quality = rows.get("quality")
    return {"on": rows.get("on") == "1",
            "new_players": rows["new_players"] == "1" if "new_players" in rows else os.environ.get("LIVE_DEFAULT") == "on",
            "quality": quality if quality in LIVE_PRESETS else QUALITY_DEFAULT}


def live_settings():
    """The owner's settings: {"on", "new_players", "quality"}. The first look at a server decides once whether broadcasts
    are on, and writes it down (as live_settings() in live_lib.php does; whichever looks first, the same answer): on when it
    broadcast before the switch existed (used_before()), off on a new one, so that a player switched on later never turns
    broadcasts on for the server. Without a database yet: off, with nothing written."""
    try:
        with db() as con:
            rows = setting_rows(con)
            if "on" not in rows:
                # The one first decision; a look at the same moment from the server writes the same, and only one stays.
                con.execute("INSERT OR IGNORE INTO LiveSetting (name, value) VALUES ('on', ?)", ("1" if used_before(con) else "0",))
                rows = setting_rows(con)
    except DB_ERRORS:
        # No database to look in (before the server's first start): nothing of broadcasts.
        rows = {}
    return settings_from(rows)


def live_settings_save(on=None, new_players=None, quality=None):
    """Changes the settings given and keeps the others, in one transaction with what goes with them: the players'
    notices, and their switches when new players start on from now. Broadcasts turned on: each player switched on hears
    of it once, between songs, as when their own switch is flipped. Turned off: each player switched on hears once that
    their broadcast ended and that broadcasts are off on the server, every live window goes at once and the recordings are
    closed, as each switch off does; the switches stay for when broadcasts are on again. A player whose own switch is off
    hears nothing of it: nothing changes for them. New players turned to start on: everyone who has played so far counts as
    chosen for (off, unless switched on), so that it reaches only those who come after."""
    if quality is not None and quality not in LIVE_PRESETS:
        raise Refused(400, "bad_quality", t("live.bad_quality"))

    def work(tx):
        """One change at a time, whole, under the broadcasts' settings' guard: two forms or API calls at once wait for each
        other, and none sees half of one. Returns what was, what is now and who is switched on."""
        rows = setting_rows(tx)
        # A save before any look: the first decision is part of it.
        first = "on" not in rows
        if first:
            rows["on"] = "1" if used_before(tx) else "0"
        was = settings_from(rows)
        given = {k: v for k, v in (("on", on), ("new_players", new_players), ("quality", quality)) if v is not None}
        now = {**was, **{k: bool(v) if k != "quality" else v for k, v in given.items()}}
        # Only what was given, and the first decision: new players follow LIVE_DEFAULT until the owner chooses.
        write_settings(tx, {**({"on": was["on"]} if first else {}), **{k: now[k] for k in given}})
        switched = [r[0] for r in tx.execute("SELECT guid FROM LiveSwitch WHERE live = 1").fetchall()]
        if now["on"] != was["on"]:
            # A new notice, with a new number, for each player switched on: "on" as broadcasts begin, "end" as they
            # end. It takes the place of one they have not read yet: only the newest change is worth a word.
            tx.execute("UPDATE LiveSwitch SET toast = ?, toast_id = toast_id + 1 WHERE live = 1", ("on" if now["on"] else "end",))
        if now["new_players"] and not was["new_players"]:
            touch_everyone(tx)
        return was, now, switched

    with db() as con:
        was, now, switched = con.write("live-settings", work)
    if now["on"] != was["on"]:
        if not now["on"]:
            for guid in switched:
                shutil.rmtree(live_folder(guid), ignore_errors=True)
            for rec in rec_all():
                if rec["open"]:
                    with open(os.path.join(rec["dir"], ".close-now"), "a", encoding="utf-8"):
                        pass
            rec_sweep_now()
        changed("recordings_page:broadcasts-on" if now["on"] else "recordings_page:broadcasts-off")
    if now["new_players"] != was["new_players"] or now["quality"] != was["quality"]:
        # What new players start with, and the quality's name, as the log of changes shows them.
        changed("recordings_page:settings", f"{'on' if now['new_players'] else 'off'}, {now['quality']}")
    return now


def touch_everyone(con):
    """Every player there is counts as chosen for by the owner, as the Players page's switch leaves them (changed_at): the
    server switches on only the players it finds untouched (server/game/live/state.php), and with new players starting
    on, those are the ones who come after. A switch already set keeps its state and its time."""
    when = int(time.time())
    con.execute("UPDATE LiveSwitch SET changed_at = ? WHERE changed_at IS NULL", (when,))
    # A player without a row yet gets one, off.
    con.execute(f"INSERT INTO LiveSwitch (guid, live, changed_at) SELECT guid, 0, ? FROM ({core.PLAYER_ROWS}) AS p WHERE guid > 0 "
                "ON CONFLICT (guid) DO NOTHING", (when, core.CHECK_UDID))


def live_counts(con):
    """How many players are switched on, and how many of them are on air now (with broadcasts on)."""
    rows = live_rows(con)
    return {"switched_on": len(rows), "on_air": sum(1 for streaming in rows.values() if streaming)}


def live_folder(guid):
    """A player's stream folder, next to the database (guid is always an int)."""
    return os.path.join(os.path.dirname(core.DB), "live", str(int(guid)))


def on_air_sql(alias=""):
    """Whose stream is on air, as the live view notes it in the database (server/portal/live_lib.php): a segment stored
    under LIVE_LISTED seconds ago (at this second or one of the LIVE_LISTED - 1 before it), not ended by the phone. A
    condition on LiveSwitch (named alias in the statement, "" for none) that binds on_air_since()."""
    p = f"{alias}." if alias else ""
    return f"{p}stream_ended IS NULL AND {p}stream_at >= ?"


# The same condition on LiveSwitch itself.
ON_AIR = on_air_sql()


def on_air_since():
    """The oldest last segment that still counts as on air (ON_AIR's value)."""
    return int(time.time()) - LIVE_LISTED + 1


def live_streaming(guid):
    """True when the player's phone stored video in the last seconds and has not ended the stream, as the live view notes
    it in the server's database (LiveSwitch.stream_at, stream_ended: the site reads the same), so that no replica of the
    admin pages needs the live view's own files."""
    try:
        with db() as con:
            return con.value(f"SELECT 1 FROM LiveSwitch WHERE guid = ? AND {ON_AIR}", (int(guid), on_air_since())) is not None
    except DB_ERRORS:
        return False


def live_set(con, guid, on):
    """Switch a player's live view. On: a new upload key, and a notice for the phone. Off: the key is
    gone (the phone's next upload is refused and it stops), and so is the video on disk at once. Every flip leaves the
    player a new notice with a new number, in place of one not read yet, which says what the switch is now and what the
    server's switch makes of it (NOTICE_OWN): flipped on and back off before the phone looked, the phone hears "off". One
    transaction under the player's guard (the game's state for them waits for it)."""

    def work(tx):
        """The switch's look and its change, whole; False when it was so already (a form sent twice)."""
        row = tx.execute("SELECT live, changed_at FROM LiveSwitch WHERE guid = ?", (guid,)).fetchone()
        # Already so: no new key, no second notice.
        if bool(row and row["live"]) == on:
            return False
        # Broadcasts on for the server, as its settings say now. Before any look at them the first decision is made here,
        # as live_settings() makes it, before this switch counts: a player switched on never turns broadcasts on for the
        # server.
        rows = setting_rows(tx)
        if "on" not in rows:
            tx.execute("INSERT OR IGNORE INTO LiveSetting (name, value) VALUES ('on', ?)", ("1" if used_before(tx) else "0",))
            rows = setting_rows(tx)
        toast = NOTICE_OWN[(rows.get("on") == "1", on)]
        # Switched off with nothing of the broadcast to watch again: its notice says so in place of where the replay is
        # (the switch's last change, when it went on, is where this broadcast's recordings start; a row from before that
        # column has none: any recording counts).
        if toast == "off" and not replay_since(guid, (row["changed_at"] or 0) if row else 0):
            toast = "off_unrecorded"
        token = secrets.token_hex(16) if on else None
        tx.execute("""INSERT INTO LiveSwitch (guid, live, token, toast, toast_id, changed_at) VALUES (?, ?, ?, ?, 1, ?)
                      ON CONFLICT (guid) DO UPDATE SET live = excluded.live, token = excluded.token,
                          toast = excluded.toast, toast_id = LiveSwitch.toast_id + 1, changed_at = excluded.changed_at""",
                   (guid, int(on), token, toast, int(time.time())))
        return True

    if not con.write(f"player:{int(guid)}", work):
        return
    if not on:
        # The live window goes; the recording stays, and the server's next sweep closes it.
        shutil.rmtree(live_folder(guid), ignore_errors=True)
        # This player's recordings only.
        for rec in rec_player(guid):
            if rec["open"]:
                with open(os.path.join(rec["dir"], ".close-now"), "a", encoding="utf-8"):
                    pass


def replay_since(guid, since):
    """True when a player has a recording that started at `since` or later (a Unix time) with something in it, that the
    owner has not hidden: a replay players can watch under LIVE. An open one counts by what it holds so far (the switch
    going off closes it and keeps it)."""
    return any(rec["id"] >= since and rec["duration_ms"] > 0 and not rec["hidden"] for rec in rec_player(guid))


def rec_root():
    """The recordings' folder, next to the database (data/state/live-rec)."""
    return os.path.join(os.path.dirname(core.DB), "live-rec")


def rec_folder(guid, rid):
    """One recording's folder (both are always ints, so it cannot name another place)."""
    return os.path.join(rec_root(), str(int(guid)), str(int(rid)))


def limit_number(text):
    """A limit as LiveSetting keeps it (its text): an int when it is whole, else a float; None for no number."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return int(value) if value.is_integer() else value


def rec_limits():
    """The owner's limits: total size in GB, age in days (each its default while it was never set, or the database cannot
    say)."""
    out = dict(REC_LIMITS_DEFAULT)
    try:
        with db() as con:
            rows = setting_rows(con)
    except DB_ERRORS:
        return out
    for key, name in REC_LIMIT_ROWS.items():
        number = limit_number(rows.get(name))
        if number is not None:
            out[key] = number
    return out


def rec_save_limits(cap_gb, days):
    """Saved in one transaction under the broadcasts' settings' guard, so that the live view reads the old limits or the new
    ones, never one of each: each as its number's text ("20", "2.5")."""
    values = {"rec_cap_gb": str(limit_number(cap_gb)), "rec_days": str(int(days))}

    def work(tx):
        tx.executemany("INSERT INTO LiveSetting (name, value) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                       sorted(values.items()))

    with db() as con:
        con.write("live-settings", work)


def rec_room(recs=None, quality=None):
    """The limits and what the recordings take of the disk, as the Recordings page shows them and the API gives them: the
    limits (cap_gb, days), the bytes used, the limit in bytes (cap), the disk's free bytes, and the whole hours of
    broadcast still left at the quality (hours_left). Up to the limit, or the disk's free space where that is less, as it
    counts as a limit too; 0 when not even an hour fits. recs: rec_all()'s list where the caller has it already; quality:
    the one the phones are asked for now, unless given."""
    limits = rec_limits()
    # The open recordings count with what they hold so far.
    used = sum(rec["size"] or 0 for rec in (rec_all() if recs is None else recs))
    # In whole bytes: a limit in GB need not be a whole number.
    cap = int(limits["cap_gb"] * 1024 ** 3)
    free = shutil.disk_usage(os.path.dirname(core.DB)).free
    room = min(cap - used, free)
    hour = per_hour(live_settings()["quality"] if quality is None else quality)
    return {"cap_gb": limits["cap_gb"], "days": limits["days"], "used": used, "cap": cap, "free": free,
            "hours_left": int(room / hour) if room >= hour else 0}


def rec_totals():
    """How many recordings there are and the bytes they take, from one look at them all: (count, bytes)."""
    recs = rec_all()
    return len(recs), sum(rec["size"] or 0 for rec in recs)


def player_names():
    """Every player's name as the pages show it, by number, for the Recordings page and the API alike: one per player
    (core.PLAYER_ROWS), without the spaces around it; {} while the database cannot be read."""
    try:
        with db() as con:
            return {r["guid"]: (r["nickname"] or "").strip() for r in con.execute(core.PLAYER_ROWS, (core.CHECK_UDID,)).fetchall()}
    except DB_ERRORS:
        return {}


def rec_over_limits(cap_gb, days):
    """The closed recordings these limits would delete, the same pick as the server's sweep (live_rec_enforce in
    server/portal/live_lib.php): too old, then the oldest first until the total fits."""
    now = time.time()
    gone, closed, total = [], [], 0
    for rec in rec_all():
        ended = rec.get("ended") or rec["started"]
        if rec["open"]:
            total += rec["size"] or 0
        elif now - ended > days * 86400:
            gone.append(rec)
        else:
            closed.append((ended, rec["id"], rec))
            total += rec["size"] or 0
    for _, _, rec in sorted(closed, key=lambda c: c[:2]):
        if total <= cap_gb * 1024 ** 3:
            break
        gone.append(rec)
        total -= rec["size"] or 0
    return gone


def folder_number(name):
    """The number a folder of the recordings is named by, or None for any other name. The server names them by plain
    numbers (a player's, then a recording's), as rec_folder() does: a name it would not make (a leading zero, a file of
    the owner's) is no recording, and rec_folder() would never find it again."""
    return int(name) if re.fullmatch(r"0|[1-9][0-9]*", name) else None


def rec_item(guid, rid):
    """One recording, or None when there is no such recording: meta.json over what every recording has, with whose it
    is (guid), its number (id), its folder (dir), whether it is still being made (open) and whether it is hidden from the
    site. An open one has only its start in meta.json: its length and size come from its list of segments so far."""
    rec = rec_folder(guid, rid)
    # Only a folder: the server makes one per recording.
    if not os.path.isdir(rec):
        return None
    try:
        with open(os.path.join(rec, "meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        # Not written yet (it is written as the recording begins) or cut off: what every recording has.
        meta = {}
    # Anything but an object is no meta.json of the server's either.
    if not isinstance(meta, dict):
        meta = {}
    item = {"started": int(rid), "duration_ms": 0, "size": 0, "songs": [], **meta,
            "guid": int(guid), "id": int(rid), "dir": rec,
            "open": os.path.exists(os.path.join(rec, ".open")),
            "hidden": os.path.exists(os.path.join(rec, ".hidden"))}
    if item["open"]:
        try:
            with open(os.path.join(rec, "segs.log"), encoding="utf-8") as f:
                lines = [line.split() for line in f]
            # A line per segment: its number, milliseconds, 1 after a break, bytes (live_lib.php writes them).
            item["duration_ms"] = sum(int(x[1]) for x in lines if len(x) == 4)
            item["size"] = sum(int(x[3]) for x in lines if len(x) == 4)
        except (OSError, ValueError):
            # No segment yet, or a line being written: what meta.json said.
            pass
    return item


def rec_player(guid):
    """A player's recordings, newest first: [] for a player who has none. Only that player's folder is read."""
    try:
        names = os.listdir(os.path.join(rec_root(), str(int(guid))))
    except OSError:
        # No folder (the server makes it with the player's first recording), or a file in its place: none.
        return []
    # One recording per folder named by a number; rec_item() leaves out what is no folder.
    found = (rec_item(guid, rid) for rid in map(folder_number, names) if rid is not None)
    return sorted((rec for rec in found if rec), key=lambda rec: rec["id"], reverse=True)


def rec_all():
    """Every recording, newest first: each player's (rec_player()), together. Each of them is read: a page that needs
    one recording or one player's asks rec_item() or rec_player()."""
    try:
        names = os.listdir(rec_root())
    except OSError:
        # No folder yet (before the first recording): none.
        return []
    # One folder per player named by a number; limits.json and anything else of the owner's are no player.
    out = [rec for guid in map(folder_number, names) if guid is not None for rec in rec_player(guid)]
    # Newest first across players, as the site lists them; a recording's number is its start.
    out.sort(key=lambda rec: rec["id"], reverse=True)
    return out


def rec_remove(guid, rid):
    """Deletes a closed recording. A running one stays (its phone is still writing to it): False."""
    rec = rec_folder(guid, rid)
    if os.path.exists(os.path.join(rec, ".open")):
        return False
    shutil.rmtree(rec, ignore_errors=True)
    status._disk_cache.clear()
    # The player's folder goes with their last one (fails, as meant, while others remain).
    try:
        os.rmdir(os.path.dirname(rec))
    except OSError:
        pass
    return True


def rec_sweep_now():
    """Has the server run its sweep now, not within the minute: it closes recordings and keeps the limits
    (server/portal/live_lib.php). A server that is down does so when it is back."""
    try:
        os.remove(os.path.join(os.path.dirname(core.DB), "live", ".swept"))
    except OSError:
        pass
    core.server_health(fresh=True)


def rec_length(ms):
    """A recording's length as the portal shows it: 4:05, or 1:04:05."""
    sec = round((ms or 0) / 1000)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"

app.jinja_env.filters["rec_length"] = rec_length

app.jinja_env.filters["rec_date"] = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
# The day alone, where the hour says nothing more.
app.jinja_env.filters["day"] = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d")


def live_rows(con):
    """Who is switched on: {guid: streaming now}, in one look (who is on air as the live view notes it, live_streaming).
    A database that cannot be read has nobody."""
    try:
        return {r[0]: bool(r[1]) for r in con.execute(
            f"SELECT guid, CASE WHEN {ON_AIR} THEN 1 ELSE 0 END FROM LiveSwitch WHERE live = 1", (on_air_since(),)).fetchall()}
    except DB_ERRORS:
        return {}


@app.route(BASE + "/recordings", methods=["GET", "POST"])
def recordings_page():
    if request.method == "POST":
        return recordings_action()
    return recordings_view()


def recordings_view(pending=None):
    """The page; pending holds limits waiting for the owner's yes, because of what they would delete."""
    # The names as the players page has them; a player's recordings stay together, newest first.
    names = player_names()
    recs = rec_all()
    groups = {}
    for rec in recs:
        groups.setdefault(rec["guid"], []).append(rec)
    # The one to watch in the page: closed ones only, the open one has no playlist yet.
    watch = next((r for r in recs if f"{r['guid']}/{r['id']}" == request.args.get("watch") and not r["open"]), None)
    # The server's switch and settings, with who is switched on and on air, at the top of the page.
    settings = live_settings()
    try:
        with db() as con:
            counts = live_counts(con)
    except DB_ERRORS:
        counts = {"switched_on": 0, "on_air": 0}
    # Nobody is on air while broadcasts are off, whatever a phone left on the disk a moment before.
    if not settings["on"]:
        counts["on_air"] = 0
    # Each quality's costs as the API gives them, with its name in the page's words.
    presets = [dict(cost, word=QUALITY_WORDS[cost["key"]]) for cost in quality_costs()]
    # The limits, the disk and the hours left as the API gives them, from the list read above.
    room = rec_room(recs, settings["quality"])
    return render_template("recordings.html", groups=groups, names=names, room=room, watch=watch, pending=pending,
                           per_hour=per_hour(settings["quality"]), settings=settings, counts=counts, presets=presets)


def recordings_action():
    """The forms of the recordings page. Unknown or malformed names are ignored."""
    action = request.form.get("action", "")
    # The server's switch: on or off, with what that does said on the page.
    if action in ("broadcasts-on", "broadcasts-off"):
        on = action == "broadcasts-on"
        if live_settings()["on"] != on:
            live_settings_save(on=on)
        flash(t("live.now_on" if on else "live.now_off"), "ok")
        return redirect(url_for("recordings_page"))
    # What new players start with, and the stream's quality, in one form.
    if action == "settings":
        before = live_settings()["quality"]
        try:
            after = live_settings_save(new_players=request.form.get("new_players") == "on", quality=request.form.get("quality", ""))
        except Refused as e:
            flash(e.words, e.tone)
            return redirect(url_for("recordings_page"))
        # Only a new quality reaches the phones and the PC player: then the page says when.
        flash(t("live.saved_quality" if after["quality"] != before else "live.saved"), "ok")
        return redirect(url_for("recordings_page"))
    if action == "limits":
        try:
            removed = set_limits(request.form.get("cap_gb", ""), request.form.get("days", ""), request.form.get("confirmed") == "1")
        except Refused as e:
            # Lower limits delete at once, for good: first the page says how much, and asks.
            if e.code == "would_delete":
                return recordings_view(e.extra["pending"])
            flash(e.words, e.tone)
            return redirect(url_for("recordings_page"))
        flash(t("rec.limits_removed", n=removed) if removed else t("rec.limits_saved"), "ok")
        return redirect(url_for("recordings_page"))
    # "hide 7/1798000000": one row's button. The rest name their recordings in the check boxes.
    verb, _, one = action.partition(" ")
    names = [one] if one else request.form.getlist("sel")
    if verb == "delete-player":
        # "delete-player 7": all of theirs; a player's number the server would not make names nobody.
        guid = folder_number(one)
        done, kept = rec_delete_player(guid) if guid is not None else (0, 0)
    else:
        done, kept = act_on(verb, names)
    word = {"hide": "rec.done_hide", "show": "rec.done_show"}.get(verb, "rec.done_delete")
    if done or kept:
        flash(t(word, n=done) + (t("rec.kept", n=kept) if kept else ""), "ok" if done else "bad")
    else:
        # A page left open: someone or the limits got there first.
        flash(t("rec.nothing"), "bad")
    return redirect(url_for("recordings_page"))


def set_limits(cap_gb, days, confirmed):
    """The recordings' limits, as the Recordings page's form sends them: a total size in GB (a number, as text or not) and
    an age in whole days. Lower limits delete recordings at once and for good: unless confirmed, they are refused with
    what they would delete (pending, for the page's question). Returns how many recordings they deleted."""
    try:
        cap_gb, days = float(str(cap_gb)), int(str(days))
        if not (0.001 <= cap_gb <= 1000000 and 1 <= days <= 36500):
            raise ValueError
    except ValueError:
        raise Refused(400, "bad_limits", t("rec.bad_limits"))
    over = rec_over_limits(cap_gb, days)
    if over and not confirmed:
        size = sum(r["size"] for r in over)
        raise Refused(409, "would_delete", message=core.plain(t("rec.limits_confirm", n=len(over), size=core.human(size)))
                      + ' Send "confirm": true to save them.', pending={"cap_gb": cap_gb, "days": days, "n": len(over), "size": size})
    rec_save_limits(cap_gb, days)
    changed("recordings_page:limits", f"{cap_gb:g} GB / {days} d")
    rec_sweep_now()
    return len(over)


def act_on(verb, names):
    """Hides (hide), shows (show) or deletes (delete, delete-player) recordings by their names ("7/1798000000"); names that
    are malformed or name no recording are left out. A recording still being made is kept. Returns (done, kept)."""
    done = kept = 0
    who = set()
    for name in names:
        m = re.fullmatch(r"(\d{1,12})/(\d{1,12})", name)
        if not m or not os.path.isdir(rec_folder(*m.groups())):
            continue
        who.add(int(m.group(1)))
        marker = os.path.join(rec_folder(*m.groups()), ".hidden")
        if verb == "hide":
            with open(marker, "a", encoding="utf-8"):
                pass
        elif verb == "show":
            if os.path.exists(marker):
                os.remove(marker)
        elif verb in ("delete", "delete-player"):
            if not rec_remove(*m.groups()):
                kept += 1
                continue
        else:
            continue
        done += 1
    if done:
        # Whose, by name as it is now, and how many: the numbers the files go by say nothing to anyone.
        try:
            with db() as con:
                whose = ", ".join(players.player_label(con, guid) for guid in sorted(who))
        except DB_ERRORS:
            whose = ", ".join(str(guid) for guid in sorted(who))
        changed(f"recordings_page:{verb}", f"{whose} ({done})")
    return done, kept


def rec_delete_player(guid):
    """Deletes all of a player's recordings, the Recordings page's "Delete all" (and the API's): act_on() over their
    list, so one still being made is kept. Returns (done, kept)."""
    return act_on("delete-player", [f"{rec['guid']}/{rec['id']}" for rec in rec_player(guid)])


@app.route(BASE + "/recordings/<int:guid>/<int:rid>/download")
def recording_download(guid, rid):
    """The whole recording as one MPEG-TS file, read as it is sent."""
    rec = rec_folder(guid, rid)
    try:
        with open(os.path.join(rec, "index.m3u8"), encoding="utf-8") as f:
            parts = [os.path.join(rec, line.strip()) for line in f if re.fullmatch(r"\d{1,12}\.ts", line.strip())]
        with open(os.path.join(rec, "meta.json"), encoding="utf-8") as f:
            started = int(json.load(f)["started"])
        length = sum(os.path.getsize(p) for p in parts)
    except (OSError, ValueError, KeyError):
        abort(404)
    # The file's name in plain letters: nicknames may hold anything.
    stamp = datetime.datetime.fromtimestamp(started).strftime("%Y%m%d-%H%M")

    def body():
        for part in parts:
            with open(part, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk

    return app.response_class(body(), mimetype="video/mp2t", headers={
        "Content-Length": str(length), "Content-Disposition": f'attachment; filename="opendmtq-recording-player{guid}-{stamp}.ts"'})


@app.route(BASE + "/recordings/<int:guid>/<int:rid>/<name>")
def recording_media(guid, rid, name):
    """The playlist and segments for watching in the page, behind this service's sign-in (guard above)."""
    if not re.fullmatch(r"index\.m3u8|\d{1,12}\.ts", name):
        abort(404)
    path = os.path.join(rec_folder(guid, rid), name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype="application/vnd.apple.mpegurl" if name == "index.m3u8" else "video/mp2t",
                     max_age=0)
