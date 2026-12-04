"""The mails of the game's MESSAGE, as the admin pages and the API write them (Mail): to everybody, to new players or to some by name,
with a gift or without, with a picture or without (MailPicture, which the players' site shows: the game's window has text alone); who opened one (PlayerMail); and the ready-made ones. The game server lists them to each player's game and gives
what is in them as one is opened (server/game/src/mails.php). A mail can be changed until its time comes; one that is out is taken back, and
another written. One that was taken back stays in the list, with who opened it, until it is removed."""

import base64
import binascii
import hashlib
import io
import json
import time

from .. import conditions, quest_rules
from . import game, goals
from .core import API_LIMITS, Refused, acting_who, changed, db, t

# The line of the game's list, and the room of the window a mail opens in: six lines of some forty letters read well.
LINE_MOST = 40
TEXT_MOST = 600
TEXT_LINES = 12
# How many days a mail waits, at most, and unless said otherwise.
DAYS_MOST = 365
DAYS = 7
# The most mails that wait at once: the game lists all of a player's.
WAITING_MOST = 100
# A picture as it is sent: a phone's photo passes, and what would fill the memory as it is opened does not.
PICTURE_MOST = 8 * 1024 * 1024
PICTURE_PIXELS = 32 * 1000 * 1000
PICTURE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
# And as it is kept: as wide as a letter on the site at twice its size, and light enough to be in every backup.
PICTURE_SIDE = 1280
PICTURE_KEPT = 400 * 1000
# The request that writes or changes a mail carries its picture as text, a third longer than its bytes.
API_LIMITS["api_mails_send"] = API_LIMITS["api_mails_change"] = PICTURE_MOST * 4 // 3 + 64 * 1024
# The minute a time in a form stands for: what was chosen as it began is now, and not past.
MINUTE = 60
# How long before its time a mail is as good as out: a change begun later than that could reach some of its players and not others.
BEFORE = 1


def read(con):
    """Every mail, the newest first, as the rules take them, with when it was made and by whom, and when it was taken back."""
    return [{"id": r[0], "set": r[1], "words": goals.load(r[2], {}), "gift": goals.load(r[3], {}), "who": r[4], "since_guid": r[5], "players": goals.load(r[6], []),
             "notice": bool(r[7]), "show_at": r[8], "until_at": r[9], "made_at": r[10], "made_by": r[11], "withdrawn_at": r[12]}
            for r in con.execute("""SELECT id, set_key, words, gift, who, since_guid, players, notice, show_at, until_at, made_at, made_by, withdrawn_at
                                    FROM Mail ORDER BY made_at DESC, id DESC""").fetchall()]


def pictures(con):
    """Which mails have a picture, with its size and its digest: {mail: {width, height, digest}}. Without the pictures themselves."""
    return {r[0]: {"width": r[1], "height": r[2], "digest": r[3]} for r in con.execute("SELECT mail_id, width, height, digest FROM MailPicture").fetchall()}


def clean_picture(sent):
    """A picture as it is kept, (type, width, height, its digest, its bytes as base64): the file's bytes (a page's form) or the same as base64 (the API),
    drawn anew, so that neither what else the file had in it (a place, a name) nor a file that is no picture is kept. None without one."""
    if not sent:
        return None
    if isinstance(sent, str):
        try:
            sent = base64.b64decode(sent, validate=True)
        except (binascii.Error, ValueError):
            raise Refused(400, "bad_picture", t("goals.picture_read")) from None
    if not isinstance(sent, bytes):
        raise Refused(400, "bad_picture", t("goals.picture_read"))
    if len(sent) > PICTURE_MOST:
        raise Refused(400, "bad_picture", t("goals.picture_large"))
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(sent), formats=PICTURE_FORMATS) as im:
            # Its size is in the file's head: asked before anything of it is unpacked.
            if im.width * im.height > PICTURE_PIXELS:
                raise Refused(400, "bad_picture", t("goals.picture_large"))
            # The way up a phone noted beside the photo, which is not kept with it.
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info else "RGB")
            im.thumbnail((PICTURE_SIDE, PICTURE_SIDE), Image.LANCZOS)
            # A photo is light enough at once; one full of small things is at a lower quality.
            for quality in (84, 70, 55, 40):
                out = io.BytesIO()
                im.save(out, "WEBP", quality=quality)
                if out.tell() <= PICTURE_KEPT:
                    break
    except Refused:
        raise
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for broken files
        raise Refused(400, "bad_picture", t("goals.picture_read")) from None
    return "image/webp", im.width, im.height, hashlib.sha256(out.getvalue()).hexdigest()[:16], base64.b64encode(out.getvalue()).decode("ascii")


def keep_picture(tx, number, pic):
    """A mail's picture (clean_picture()) in the place of the one it has, or none, in the caller's transaction."""
    tx.execute("DELETE FROM MailPicture WHERE mail_id = ?", (number,))
    if pic:
        tx.execute("INSERT INTO MailPicture (mail_id, type, width, height, digest, data) VALUES (?, ?, ?, ?, ?, ?)", (number, *pic))


def picture(number):
    """A mail's picture: (its type, its bytes), or Refused."""
    with db() as con:
        one(con, number)
        row = con.execute("SELECT type, data FROM MailPicture WHERE mail_id = ?", (number,)).fetchone()
    if row is None:
        raise Refused(404, "no_picture", t("goals.no_picture"))
    return row[0], base64.b64decode(row[1])


def state_of(mail, now):
    """taken_back, not_sent (taken back before its time came), over (its time has passed), later (not there yet) or on."""
    if mail["withdrawn_at"]:
        return "not_sent" if mail["withdrawn_at"] < mail["show_at"] else "taken_back"
    return "over" if mail["until_at"] is not None and now >= mail["until_at"] else "later" if now < mail["show_at"] else "on"


def version_of(mail, pic):
    """What tells a mail from what it was before a change, its picture (pictures()[its number] or None) and whether it was taken back with it."""
    return goals.version(*(mail[part] for part in ("words", "gift", "who", "players", "notice", "show_at", "until_at")), bool(mail["withdrawn_at"]), pic and pic["digest"])


def view(con, mail, known, players, opened, pics):
    """One mail as the pages and the API show it. players: every player's number; opened: how many opened it; pics: pictures()."""
    words = mail["words"]
    return {"id": mail["id"], "set": mail["set"] or None, "state": state_of(mail, int(time.time())), "line": quest_rules.both(words.get("line")), "text": quest_rules.both(words.get("text")) or {"ko": "", "en": ""},
            "words": words, "gift": known.gift(mail["gift"]) if mail["gift"] else None, "picture": pics.get(mail["id"]), **goals.who_view(con, mail, known),
            # To how many it is now: new players since it was made, or those it names that are still there.
            "to": sum(quest_rules.for_player(mail, guid) for guid in players), "opened": opened, "notice": mail["notice"],
            "from": mail["show_at"], "until": mail["until_at"], "made": mail["made_at"], "by": mail["made_by"], "taken_back": mail["withdrawn_at"],
            "version": version_of(mail, pics.get(mail["id"]))}


def listed():
    """Every mail, the newest first, and the ready-made ones: {items, sets: [{key, line, gift, who, on}]}."""
    with db() as con:
        known, rows = goals.Known(con), read(con)
        players = list(goals.Everyone(con, known).players)
        opened = {r[0]: r[1] for r in con.execute("SELECT mail_id, COUNT(*) FROM PlayerMail GROUP BY mail_id").fetchall()}
        pics = pictures(con)
        items = [view(con, mail, known, players, opened.get(mail["id"], 0), pics) for mail in rows]
    waiting = {m["set"] for m in items if m["state"] == "on"}
    return {"items": items, "sets": [{"key": key, "line": ready["words"]["line"], "text": ready["words"]["text"], "gift": known.gift(ready["gift"]), "who": ready["who"], "on": key in waiting}
                                     for key, ready in conditions.book()["mails"].items()]}


def one(con, number, if_version=None):
    """The mail of this number, as read() has it, or Refused. if_version: the version whoever changes it saw, None where they do not say."""
    found = next((m for m in read(con) if m["id"] == number), None)
    if if_version is not None:
        goals.meanwhile(if_version, version_of(found, pictures(con).get(number)) if found else None)
    if found is None:
        raise Refused(404, "mail_not_found", t("goals.no_mail"))
    return found


def put(tx, mail, set_key=""):
    """A mail's row, in the caller's transaction: its number."""
    now = int(time.time())
    if sum(state_of(m, now) in ("on", "later") for m in read(tx)) >= WAITING_MOST:
        raise Refused(400, "too_many_mails", t("goals.mails_full", n=WAITING_MOST))
    number = goals.next_number(tx, "Mail")
    tx.execute("""INSERT INTO Mail (id, set_key, words, gift, who, since_guid, players, notice, show_at, until_at, made_at, made_by, withdrawn_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
               (number, set_key, *columns(mail), now, acting_who() or ""))
    return number


def columns(mail):
    """The columns of a mail from its words to its times, as they are kept."""
    return (json.dumps(mail["words"], ensure_ascii=False), json.dumps(mail["gift"], ensure_ascii=False), mail["who"], mail["since_guid"], json.dumps(mail["players"]),
            int(mail["notice"]), mail["show_at"], mail["until_at"])


def checked(con, sent, known, was=None):
    """A mail as it is sent, in the shape its row has, but for its picture; what is left out stays as it was (was), or is a new one's."""
    now = int(time.time())
    out = dict(was or {"words": {}, "gift": {}, "who": "all", "since_guid": 0, "players": [], "notice": False, "show_at": now, "until_at": now + DAYS * 86400})
    words = {part: goals.both_words(sent.get(part), most, part) if part in sent else out["words"].get(part, {}) for part, most in (("line", LINE_MOST), ("text", TEXT_MOST))}
    if not words["line"]:
        raise Refused(400, "bad_line", t("goals.no_line"))
    if any("\n" in text for text in words["line"].values()):
        raise Refused(400, "bad_line", t("goals.one_line"))
    if any(text.count("\n") >= TEXT_LINES for text in words["text"].values()):
        raise Refused(400, "bad_text", t("goals.text_lines", n=TEXT_LINES))
    out["words"] = {part: said for part, said in words.items() if said}
    # How long it waits, from its time on, whichever of the two is sent.
    wait = None if out["until_at"] is None else out["until_at"] - out["show_at"]
    if "days" in sent:
        days = None if sent["days"] in (None, "") else game.whole(sent["days"])
        if sent["days"] not in (None, "") and (days is None or not 1 <= days <= DAYS_MOST):
            raise Refused(400, "bad_days", t("goals.bad_days", n=DAYS_MOST))
        wait = None if days is None else days * 86400
    if "from" in sent:
        show_at = goals.moment(sent["from"]) or now
        if show_at <= now - MINUTE:
            raise Refused(400, "bad_from", t("goals.bad_from"))
        out["show_at"] = max(show_at, now)
    out["until_at"] = None if wait is None else out["show_at"] + wait
    if "gift" in sent:
        gift = goals.clean(quest_rules.clean_gifts, [sent["gift"]] if sent["gift"] else [], known.gifts(), 1)
        out["gift"] = gift[0] if gift else {}
    if "who" in sent or "players" in sent:
        who = sent.get("who") or out["who"]
        # New players stay those since it was first for them.
        if who != "new" or out["who"] != "new":
            out["who"], out["since_guid"], out["players"] = goals.for_whom(con, who, sent.get("players", out["players"]))
    if "notice" in sent:
        out["notice"] = bool(sent["notice"])
    return out


def shown(con, number, known):
    """One mail as it is shown after a change."""
    opened = con.execute("SELECT COUNT(*) FROM PlayerMail WHERE mail_id = ?", (number,)).fetchone()[0]
    return view(con, one(con, number), known, list(goals.Everyone(con, known).players), opened, pictures(con))


def send(sent):
    """Writes a mail: {line and text ({ko, en}, one of them alone going to both), gift ({type, value} or None), picture (a picture file's bytes, or
    the same as base64), who (all, new, some), players, days (how long it waits, 7 unless said; None for one that stays), from (a time; now without), notice (told over the game)}. Returns it."""
    sent = sent if isinstance(sent, dict) else {}
    # Drawn before the database is taken: a large one takes a moment.
    pic = clean_picture(sent.get("picture"))
    with db() as con:
        known = goals.Known(con)

        def work(tx):
            made = put(tx, checked(tx, sent, known))
            keep_picture(tx, made, pic)
            return made

        out = shown(con, con.write("mails", work), known)
    changed("mails:send", out["line"]["en"])
    return out


def change(number, sent):
    """Changes a mail whose time has not come: what send() takes of it, and what is left out stays (picture: None takes it away; if_version: the
    version of it that was seen). As its time comes it is sent as it was or as it is now, to everybody the same. Returns it."""
    sent = sent if isinstance(sent, dict) else {}
    pic = clean_picture(sent.get("picture"))
    with db() as con:
        known = goals.Known(con)

        def work(tx):
            was = one(tx, number, sent.get("if_version"))
            if was["withdrawn_at"]:
                raise Refused(409, "mail_taken_back", t("goals.mail_taken_back"))
            new = checked(tx, sent, known, was)
            tx.execute("UPDATE Mail SET words = ?, gift = ?, who = ?, since_guid = ?, players = ?, notice = ?, show_at = ?, until_at = ? WHERE id = ?", (*columns(new), number))
            if "picture" in sent:
                keep_picture(tx, number, pic)
            # Asked last, so that it holds as the change is kept: a game that asks from its time on has all of it.
            if was["show_at"] - time.time() < BEFORE:
                raise Refused(409, "mail_sent", t("goals.mail_sent"))

        con.write("mails", work)
        out = shown(con, number, known)
    changed("mails:change", out["line"]["en"])
    return out


def name_of(mail):
    """A mail in the log of changes."""
    return (quest_rules.both(mail["words"].get("line")) or {"en": str(mail["id"])})["en"]


def withdraw(number, if_version=None):
    """Takes a mail back from those who have not opened it, or does not send one whose time has not come; it stays in the list. What others were
    given stays theirs. if_version: the version of it that was seen."""
    with db() as con:
        def work(tx):
            mail, now = one(tx, number, if_version), time.time()
            if not mail["withdrawn_at"]:
                # One whose time is as good as there was out: somebody may open it in that moment.
                at = max(int(now), mail["show_at"]) if mail["show_at"] - now < BEFORE else int(now)
                tx.execute("UPDATE Mail SET withdrawn_at = ? WHERE id = ?", (at, number))
            return mail

        mail = con.write("mails", work)
    if not mail["withdrawn_at"]:
        changed("mails:withdraw", name_of(mail))


def remove(number, if_version=None):
    """Takes a mail that was taken back or not sent from the list for good, with its picture and who opened it. What it gave stays theirs."""
    with db() as con:
        def work(tx):
            mail = one(tx, number, if_version)
            if not mail["withdrawn_at"]:
                raise Refused(409, "mail_there", t("goals.mail_there"))
            keep_picture(tx, number, None)
            tx.execute("DELETE FROM PlayerMail WHERE mail_id = ?", (number,))
            tx.execute("DELETE FROM Mail WHERE id = ?", (number,))
            return mail

        mail = con.write("mails", work)
    changed("mails:remove", name_of(mail))


def opened(number, most=500):
    """Who opened a mail, the newest first: [{id, name, at, how}], how game or site."""
    with db() as con:
        one(con, number)
        rows = con.execute("SELECT guid, opened_at, how FROM PlayerMail WHERE mail_id = ? ORDER BY opened_at DESC LIMIT ?", (number, most)).fetchall()
        names = goals.Everyone(con, None).players if rows else {}
    return [{"id": r[0], "name": names[r[0]], "at": r[1], "how": r[2]} for r in rows if r[0] in names]


def switch_set(key, on):
    """A ready-made mail on (written, staying until it is taken back) or off (taken back)."""
    if key not in conditions.book()["mails"]:
        raise Refused(404, "set_not_found", t("goals.no_set"))
    ready = conditions.book()["mails"][key]

    def work(tx):
        now = int(time.time())
        there = [m for m in read(tx) if m["set"] == key and state_of(m, now) == "on"]
        if bool(there) == bool(on):
            return False
        if on:
            who, since, named = goals.for_whom(tx, ready["who"], [])
            put(tx, {"words": ready["words"], "gift": ready["gift"], "who": who, "since_guid": since, "players": named, "notice": False, "show_at": now, "until_at": None}, key)
        else:
            tx.execute("UPDATE Mail SET withdrawn_at = ? WHERE set_key = ? AND withdrawn_at IS NULL", (now, key))
        return True

    with db() as con:
        if con.write("mails", work):
            changed("mails:set-on" if on else "mails:set-off", ready["words"]["line"]["en"])


def player_mails(pid):
    """A player's mails: {who, items}, those waiting and those opened, the newest first."""
    with db() as con:
        who = game.player_or_refuse(con, pid, None)
        known, now = goals.Known(con), int(time.time())
        had = {r[0]: (r[1], r[2]) for r in con.execute("SELECT mail_id, opened_at, how FROM PlayerMail WHERE guid = ?", (pid,)).fetchall()}
        pics = pictures(con)
        items = [{"id": m["id"], "line": quest_rules.both(m["words"].get("line")), "text": quest_rules.both(m["words"].get("text")) or {"ko": "", "en": ""}, "gift": known.gift(m["gift"]) if m["gift"] else None,
                  "picture": pics.get(m["id"]), "from": m["show_at"], "until": m["until_at"], "opened": had.get(m["id"], (None, None))[0], "how": had.get(m["id"], (None, None))[1]}
                 for m in read(con) if m["id"] in had or (state_of(m, now) == "on" and quest_rules.for_player(m, pid))]
    return {"who": who, "items": items}
