"""The Notices page's Discord and Slack card: the chats the server tells of what happens on it, through webhooks.

The owner adds a webhook's address and picks what its chat hears of: a player starting a broadcast and its end, a new #1 on
a song's chart, a new #1 of the month, a quest done, a closed song opened, maintenance on and off. A loop of the worker (opendmtq_tools/worker.py, inside
this service on one PC; not the game's PHP, whose saves must never wait on a chat) looks every few seconds at what the
server keeps: the play log (PlayLog) and the best scores (Play),
who is on air (site.live_now()), and the maintenance notice. What happened since its last look goes into a queue in the
database, a message for each webhook that takes it, and each queued message is sent once, with retries.

Once only, even with two of these loops on one database (a restart that overlaps the old run, a worker whose lease ran
out): each look writes what it found and how far it read in one transaction under the webhooks' guard that first checks
nobody else wrote since (a number that rises with each write), and each message is claimed in a transaction of its own
before it is sent.

A webhook's address is a secret (whoever has it can post to the chat): it stays in the database and leaves it only for the
chat. Pages, the API and the log of changes show it masked. Each webhook speaks one language, the admin page's when it was
added (the server has no language of its own), and can be changed."""

import calendar
import datetime
import functools
import http.client
import ipaddress
import json
import math
import os
import re
import contextlib
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import flash, has_request_context, redirect, request, session, url_for

from .. import metrics, shared, songs, strings, windows_client
from ..data import move
from . import auth, core, goals, notices, site
from .core import DB_ERRORS, Refused, ago, app, BASE, changed, t, tp

# What a chat can hear of, in the card's order. Ticked as a new webhook comes: every one (a broadcast's end as its start) but the
# quests and the songs opened, which are many on a server with quests.
EVENTS = ("live_on", "live_off", "chart_top", "month_top", "quest_done", "song_opened", "maint_on", "maint_off")
DEFAULT_EVENTS = tuple(e for e in EVENTS if e not in ("quest_done", "song_opened"))
# Each event's words on the card, as keys of strings.py (written out: the strings' test finds them so).
EVENT_WORDS = {"live_on": "hook.ev_live_on", "live_off": "hook.ev_live_off", "chart_top": "hook.ev_chart_top",
               "month_top": "hook.ev_month_top", "quest_done": "hook.ev_quest_done", "song_opened": "hook.ev_song_opened", "maint_on": "hook.ev_maint_on", "maint_off": "hook.ev_maint_off"}

# The languages a webhook speaks, with their names as the language switch names them.
LANGUAGES = ("en", "ko")
LANGUAGE_WORDS = {"en": "hook.lang_en", "ko": "hook.lang_ko"}

# The hosts whose chats take Discord's messages; every other host gets Slack's (Slack, and the chats that take Slack's
# incoming webhooks).
DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com", "ptb.discordapp.com",
                 "canary.discordapp.com"}

# The longest address taken: a Discord or Slack webhook's is about 120 characters.
URL_MAX = 1000

# The server itself and its network link's own addresses (loopback, link-local such as a cloud's metadata at
# 169.254.169.254, the unspecified one, this machine's own on any of its networks, the game server's) are no chat: a webhook
# there would let a test's answer say what answers on the server's own ports. Refused when added and found out again when a
# message would go (a name may lead there). The tests' stand-in chats on the loopback set this (a chat on the local network
# is one, and needs nothing).
LOOPBACK_OK = False

# An address no machine holds (TEST-NET-1, IPv6's documentation prefix), of each version: a machine that lets a program
# take one for its end of a connection lets it take any (Linux's ip_nonlocal_bind), and taking one tells nothing there.
NOBODYS = {4: ipaddress.ip_address("192.0.2.1"), 6: ipaddress.ip_address("2001:db8::1")}


def own_address(address):
    """True for an address (a string) of the server itself or of its network link: loopback, link-local, unspecified, an
    IPv4 one of those written as IPv6."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    # An IPv4 address written as IPv6 (::ffff:127.0.0.1) is that IPv4 address.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or ip.is_unspecified


def _takes(ip):
    """True when this machine lets a program take the address (an ipaddress object) for its own end of a connection."""
    try:
        # A datagram socket bound to it and closed at once: nothing is sent, no port stays taken.
        with socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((str(ip), 0))
        return True
    except OSError:
        # Not this machine's (or no such version of the address here).
        return False


def this_servers(address):
    """True for an address (a string) of the server's own beyond the loopback and its network link's (own_address): one of
    this machine's on any of its networks (a container's own, the LAN's, a public one: it may take it for its end of a
    connection, where it does not let a program take any), or the game server's (SERVER_URL's, another container's in
    Docker Compose). The name the machine goes by leads to one of them."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    # An IPv4 address written as IPv6 (::ffff:192.168.0.10) is that IPv4 address.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # One this machine takes for its own, where it does not take any (where it does, that tells nothing).
    if _takes(ip) and not _takes(NOBODYS[ip.version]):
        return True
    # The game server's, as these pages reach it (in Docker Compose another container, in the same network).
    return str(ip) in auth.server_addresses()


# How often the loop looks, in seconds.
EVERY = 5
# The plays read at one look at most: a burst after a long pause is read over a few looks.
BATCH = 500
# How long a player must be off air before their broadcast counts as ended: a short drop of the phone's upload is no end.
OFF_AIR = 60
# How long to wait for a chat's answer, in seconds.
TIMEOUT = 5
# The waits before each next try of a message that did not go through, in seconds; after the last one it is given up.
BACKOFF = (10, 30, 60, 120, 300, 600, 1200)
# A message still not sent this long after its event is given up (news an hour late reads as news of now).
GIVE_UP = 1800
# How long a message being sent may take before it counts as lost (the process sending it stopped): far longer than a send
# takes. It is never sent again: the chat may have taken it (at most once).
CLAIM = 600
# The messages sent at one look, at most, and to one chat (Discord lets a webhook post about 5 every 2 seconds).
SEND_AT_ONCE, SEND_PER_CHAT = 20, 5
# How long sent and given-up messages stay in the queue's table, for the card's counts.
KEEP_DONE = 86400

# The tables are the schema's (server/schema/schema.json), made by the migrations before any part of the server starts.
# A webhook (Webhook): its address, the format its host takes, its language, the events it takes (a comma list), who
# added it and when, its last message sent and its last failure (when, what kind, the HTTP status), and how many messages
# it gave up on. The queue (WebhookMessage): one message for one webhook, by the event's key (one event is queued once per
# webhook), its data as JSON, when what it tells happened and when it is next due (to the fraction of a second), its
# tries, which process is sending it and until when it may, where it is (waiting, sending, sent, failed, dropped) and when
# it ended. What the loop knew at its last look (WebhookState, one row, JSON): its number (rev), how far it read the play
# log, this month's #1, who was on air, the maintenance notice. Each chart's #1 as the loop last knew it (WebhookTop, as
# the site's leaderboard orders them).

# The guard of every write of the webhooks' tables: the loop's looks and sends, and the owner's changes.
GUARD = "webhooks"

# The webhooks' columns, named (a row of one is read by them).
COLUMNS = ("id", "url", "kind", "lang", "events", "made_by", "made_at", "ok_at", "fail_at", "fail_code", "fail_status", "gave_up")

# Adding, changing and deleting webhooks one at a time in this process, and a SQLite restore with them: none comes or goes
# between a restore's look at today's webhooks and the database taking the restored one's place. (A network database's
# restore is one transaction that every write waits for at its guard.)
LOCK = threading.RLock()

# A failure's kinds, with their words (keys of strings.py, written out).
FAIL_WORDS = {"gone": "hook.fail_gone", "refused": "hook.fail_refused", "bad": "hook.fail_bad", "limited": "hook.fail_limited",
              "local": "hook.fail_local",
              "server": "hook.fail_server", "timeout": "hook.fail_timeout", "unreachable": "hook.fail_unreachable",
              "redirect": "hook.fail_redirect"}

# The zero-width space that breaks a mention: "@everyone" in a name stays text, it calls nobody.
ZW = "​"
# The longest name a message holds, in characters: a player's nickname is theirs and the game sets it no length, and
# Discord refuses an embed whose text is too long. A longer one is cut, its end marked.
NAME_MAX = 64
# What Markdown makes a link, a picture or emphasis of in a text the chats that take Slack's messages may read as Markdown
# (Mattermost does): escaped with a backslash in the values of Slack's fallback text, so a name shows as it is.
MARKDOWN = re.compile(r"([\\`*_~\[\]()!])")
# What Discord reads as formatting in an embed's text: escaped with a backslash, so a name shows as it is.
DISCORD_MARKUP = re.compile(r"([\\*_~`|<>\[\]#\-])")

# Each event's colour on Discord: the colour of the site's part its link leads to (style.css), and the warning colour for
# maintenance; an end in the plain grey.
COLOURS = {"live_on": 0xFF5F72, "live_off": 0x5C6773, "chart_top": 0x6FD6FF, "month_top": 0xC491FF, "quest_done": 0xC491FF, "song_opened": 0x6FD6FF, "maint_on": 0xFFCF3D,
           "maint_off": 0x8CF23D, "test": 0x8CF23D}


# ------------------------------------------------------------------------------ the tables

def connect():
    """A handle on the server's database for a with block (core.db(), looked up at each call: what a test traces is the
    one it sets): each statement on its own is committed as it runs, each change of several is one write under the
    webhooks' guard."""
    return core.db()


def has_table(con):
    """True when the webhooks' table is there: the schema's, made by the migrations (the layer's catalogue, on every
    backend)."""
    return con.table_exists("Webhook")


@contextlib.contextmanager
def one_moment(con):
    """Reads from one moment of the database while writers go on: SQLite's read transaction (its snapshot, in write-ahead
    mode); MySQL's, MariaDB's and PostgreSQL's consistent snapshot (move.consistent_read)."""
    if con.dialect == "sqlite":
        # odq:sqlite: SQLite's read transaction, its snapshot.
        con.raw.execute("BEGIN")
        try:
            yield
        finally:
            # odq:sqlite: its end.
            con.raw.execute("COMMIT")
        return
    with move.consistent_read(con):
        yield


# ------------------------------------------------------------------------------ an address

# The endings Discord gives a webhook's address for other services' messages (its token stays before them): /slack takes
# Slack's format, /github GitHub's own events, which these messages are not.
DISCORD_ENDINGS = ("slack", "github")


def pieces_of(url):
    """An address's host (with a port it names) and its path's parts."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "") + (f":{parts.port}" if parts.port else "")
    return host, [p for p in parts.path.split("/") if p]


def host_name(url):
    """An address's host name as the hosts above are written: in lower case, without the dot a fully written name may end
    in (discord.com. is discord.com)."""
    return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")


def kind_of(url):
    """The format a webhook's address takes: Discord's for Discord's hosts, Slack's for every other, and for a Discord
    address that ends in /slack (Discord takes Slack's messages there)."""
    host = host_name(url)
    if host in DISCORD_HOSTS:
        return "slack" if pieces_of(url)[1][-1:] == ["slack"] else "discord"
    return "slack"


def check_url(raw):
    """An address as typed, as a webhook's: http or https, a host, no name or password in it, no spaces or other unseen
    characters, not longer than URL_MAX, and not Discord's ending for GitHub's events. Refused (400 bad_url) otherwise."""
    url = (raw or "").strip()
    try:
        parts = urllib.parse.urlsplit(url)
        # The port, read now: a port that is no number fails here, not when a message is sent.
        _ = parts.port
    except ValueError:
        raise Refused(400, "bad_url", t("hook.bad_url"))
    # Printable and without spaces: a pasted address with a line break or a space in it is no address.
    if (not url or len(url) > URL_MAX or not url.isprintable() or re.search(r"\s", url) or parts.scheme.lower() not in ("http", "https")
            or not parts.hostname or parts.username is not None or parts.password is not None):
        raise Refused(400, "bad_url", t("hook.bad_url"))
    # Discord's address for GitHub's events takes nothing else.
    if host_name(url) in DISCORD_HOSTS and pieces_of(url)[1][-1:] == ["github"]:
        raise Refused(400, "bad_url", t("hook.github"))
    # The server itself, by its name (written with its last dot or not) or its numbers, or its network link's own addresses.
    host = host_name(url)
    if not LOOPBACK_OK and (host == "localhost" or host.endswith(".localhost") or own_address(host) or this_servers(host)):
        raise Refused(400, "bad_url", t("hook.local"))
    return url


def masked(url):
    """An address as the pages show it, its secret masked (dots, then its last four characters): Discord's token, after the
    webhook's id (an ending of Discord's own after it stays as it is); the last part of Slack's; of any other chat's, its
    whole path as one (where its secret is is not known: its first part may be it). A query, which can hold a key too, the
    same way."""
    parts = urllib.parse.urlsplit(url)
    host, pieces = pieces_of(url)
    hostname = host_name(url)
    if hostname in DISCORD_HOSTS and len(pieces) >= 4 and pieces[:2] == ["api", "webhooks"]:
        # api/webhooks/<id>/<token>[/slack]: the token masked, the rest as it is.
        ending = pieces[4:] if pieces[4:] and pieces[4] in DISCORD_ENDINGS else []
        shown = pieces[:3] + ["••••" + pieces[3][-4:]] + ending
    elif hostname == "hooks.slack.com" and pieces:
        # services/<team>/<bot>/<secret>: the last part masked.
        shown = pieces[:-1] + ["••••" + pieces[-1][-4:]]
    else:
        # Every part masked as one.
        shown = ["••••" + "/".join(pieces)[-4:]] if pieces else []
    out = host + ("/" + "/".join(shown) if shown else "")
    if parts.query:
        out += "?••••" + parts.query[-4:]
    return out


def check_events(events):
    """The events a webhook takes, in the card's order: each one known, at least one. Refused (400) otherwise."""
    picked = list(events or [])
    if not picked or any(e not in EVENTS for e in picked):
        raise Refused(400, "bad_events", t("hook.no_events") if not picked else t("hook.bad_events"))
    return [e for e in EVENTS if e in picked]


def check_language(language):
    """A webhook's language: one of LANGUAGES. Refused (400) otherwise."""
    if language not in LANGUAGES:
        raise Refused(400, "bad_language", t("hook.bad_language"))
    return language


# ------------------------------------------------------------------------------ what the card and the API show

def failure_words(code, status, language=None):
    """A failure in words, in the page's language (or language), for the card and the API."""
    key = FAIL_WORDS.get(code, "hook.fail_unreachable")
    values = {"status": status or "", "seconds": TIMEOUT}
    return strings.text(language, key, **values) if language else tp(key, **values)


def view(row, waiting=0):
    """A webhook as the card and the API show it: its address masked, never whole."""
    # A success clears the failure before it (note_result): one there is the last result.
    failing = bool(row["fail_at"])
    # The format by its address as it is read now (kind_of): one kept before a host's last dot was read as the host.
    return {"id": int(row["id"]), "address": masked(row["url"]), "kind": kind_of(row["url"]), "language": row["lang"],
            "events": [e for e in EVENTS if e in row["events"].split(",")], "made_by": row["made_by"], "made_at": int(row["made_at"]),
            "last_sent": int(row["ok_at"]) if row["ok_at"] else None,
            # The last failure, while nothing went through since.
            "last_failure": {"at": int(row["fail_at"]), "code": row["fail_code"], "status": row["fail_status"],
                             "message": failure_words(row["fail_code"], row["fail_status"])} if failing else None,
            "waiting": int(waiting), "given_up": int(row["gave_up"] or 0)}


def listing():
    """Every webhook as view() shows it, the first added first, with how many messages wait for each."""
    with connect() as con:
        if not has_table(con):
            return []
        waiting = {r[0]: r[1] for r in con.execute("SELECT hook, COUNT(*) FROM WebhookMessage WHERE state = 'waiting' GROUP BY hook").fetchall()}
        return [view(r, waiting.get(r["id"], 0)) for r in con.execute(f"SELECT {', '.join(COLUMNS)} FROM Webhook ORDER BY id").fetchall()]


def failing():
    """The webhooks whose last try failed, as view() shows them: the status page's things to look at name them."""
    try:
        return [h for h in listing() if h["last_failure"]]
    except DB_ERRORS:
        return []


def find(con, hook):
    """A webhook's row by its id, or Refused (404)."""
    row = con.execute(f"SELECT {', '.join(COLUMNS)} FROM Webhook WHERE id = ?", (hook,)).fetchone()
    if not row:
        raise Refused(404, "webhook_not_found", t("hook.gone"))
    return row


# ------------------------------------------------------------------------------ what the owner does

def add(url, language, events):
    """Adds a webhook: its address (check_url), its language and the events it takes. Returns it as view() shows it.
    Refused: no address of a webhook, an address there already, no events or an unknown one, an unknown language."""
    url, language, events = check_url(url), check_language(language), check_events(events)
    # Who adds it: the admin signed in, or the API's token's; nobody outside a request (a test, a command).
    who = core.acting_who() if core.has_request_context() else ""

    def work(tx):
        """The webhook in, in one transaction under the webhooks' guard: its id."""
        # The first webhook: the loop starts from now, with nothing of what happened before it.
        if not tx.execute("SELECT 1 FROM Webhook").fetchone():
            forget_state(tx)
        tx.execute("INSERT INTO Webhook (url, kind, lang, events, made_by, made_at) VALUES (?, ?, ?, ?, ?, ?)",
                   (url, kind_of(url), language, ",".join(events), who, int(time.time())))
        return tx.insert_id()

    with LOCK:
        with connect() as con:
            try:
                made = con.write(GUARD, work)
            except core.DbError as e:
                # The address is there already (its key): nothing added.
                if e.kind == "constraint":
                    raise Refused(409, "webhook_taken", t("hook.taken"))
                raise
            row = find(con, made)
    changed("webhook_new:", masked(url))
    return view(row)


def change(hook, language=None, events=None):
    """Changes a webhook's language and the events it takes (each when given). Returns it as view() shows it."""
    with LOCK, connect() as con:
        row = find(con, hook)
        language = row["lang"] if language is None else check_language(language)
        events = row["events"].split(",") if events is None else check_events(events)
        con.execute("UPDATE Webhook SET lang = ?, events = ? WHERE id = ?", (language, ",".join(events), hook))
        row = find(con, hook)
        waiting = con.execute("SELECT COUNT(*) FROM WebhookMessage WHERE hook = ? AND state = 'waiting'", (hook,)).fetchone()[0]
    changed("webhook_action:save", masked(row["url"]))
    return view(row, waiting)


def delete(hook):
    """Deletes a webhook, and the messages waiting for it. Returns its address masked."""
    def work(tx):
        """The webhook and its queue gone, in one transaction under the webhooks' guard."""
        tx.execute("DELETE FROM WebhookMessage WHERE hook = ?", (hook,))
        tx.execute("DELETE FROM Webhook WHERE id = ?", (hook,))
        # The last one gone: nothing is followed any more, and a webhook added later starts from its own moment.
        if not tx.execute("SELECT 1 FROM Webhook").fetchone():
            forget_state(tx)

    with LOCK, connect() as con:
        row = find(con, hook)
        con.write(GUARD, work)
    changed("webhook_action:delete", masked(row["url"]))
    return masked(row["url"])


def send_test(hook):
    """Sends a test message to a webhook now, and notes how it went on it as any message is noted. Returns
    {"sent", "status", "code", "message"}: whether the chat took it, its HTTP status and, when it did not, why in words."""
    with connect() as con:
        row = find(con, hook)
    result = post(row["url"], payload(kind_of(row["url"]), row["lang"], "test", {"events": row["events"].split(",")}, int(time.time())))
    note_result(hook, result)
    changed("webhook_action:test", masked(row["url"]))
    return {"sent": result["ok"], "status": result["status"], "code": None if result["ok"] else result["code"],
            # A test is not sent again: a chat that asked to wait has its own words for it.
            "message": t("hook.test_sent", address=masked(row["url"])) if result["ok"] else
            (tp("hook.fail_limited_test", status=result["status"]) if result["code"] == "limited" else failure_words(result["code"], result["status"]))}


# ------------------------------------------------------------------------------ the messages

def unmention(text):
    """A name or a message as text that calls nobody: every @ broken (a zero-width space after it)."""
    return str(text if text is not None else "").replace("@", "@" + ZW)


def discord_text(text):
    """Text for a Discord embed: mentions broken, its formatting characters escaped, so it shows as it is."""
    return DISCORD_MARKUP.sub(r"\\\1", unmention(text))


def slack_text(text):
    """Text for Slack's markup (the message's fallback): mentions broken, its three control characters escaped."""
    return unmention(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_value(text):
    """A name, a song or a message for Slack's fallback text: Markdown's marks escaped (for the chats that read it as
    Markdown), then as slack_text()."""
    return slack_text(MARKDOWN.sub(r"\\\1", str(text)))


def cut(name):
    """A name as a message holds it: NAME_MAX characters at most, a longer one cut with its end marked."""
    name = str(name if name is not None else "")
    return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "…"


def values_of(data, fn):
    """data with each of its texts (names, a song, a chart, a message) passed through fn, a format's escaping; numbers and
    lists as they are."""
    return {k: fn(v) if isinstance(v, str) else v for k, v in data.items()}


def length_words(language, seconds):
    """How long a broadcast ran, in words: seconds, minutes, or hours and minutes."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return strings.text(language, "hook.len_sec", n=seconds)
    if seconds < 3600:
        return strings.text(language, "hook.len_min", n=seconds // 60)
    return strings.text(language, "hook.len_h_min", h=seconds // 3600, m=seconds // 60 % 60)


def month_words(language, start):
    """A month by its rankings' start (UTC, as the game counts it), in words: November 2026, 2026년 11월."""
    month = datetime.datetime.fromtimestamp(start, datetime.timezone.utc)
    return f"{month.year}년 {month.month}월" if language == "ko" else f"{calendar.month_name[month.month]} {month.year}"


def number(n):
    """A score with separators, as the site writes it."""
    return f"{int(n):,}"


def site_address():
    """Where players reach the site, as the installer and the launcher keep it: HTTPS where the server has it and is not
    on a local network address, plain HTTP otherwise."""
    return windows_client.site_url(core.site_scheme(core.server_health()) == "https", core.PUBLIC_HOST)


def words_of(language, kind, data):
    """An event in words for its chat: (title, sentence, the link's words, the link's path on the site). The sentence holds
    names and songs as they are; each format escapes them its own way."""
    server = core.server_name()
    say = lambda key, **values: strings.text(language, key, **values)
    if kind == "live_on":
        sentence = say("hook.msg_live_on_song", name=data["name"], song=data["song"], chart=data["chart"]) if data.get("song") \
            else say("hook.msg_live_on", name=data["name"])
        return say("hook.msg_live_on_title"), sentence, say("hook.link_live"), f"/opendmtq/live.php?p={int(data['player'])}"
    if kind == "live_off":
        # Watched again from its recording; one with none leads to the player on the live page, with their past broadcasts.
        link = (say("hook.link_replay"), f"/opendmtq/live.php?r={int(data['player'])}-{int(data['rec'])}") if data.get("rec") \
            else (say("hook.link_live"), f"/opendmtq/live.php?p={int(data['player'])}")
        return (say("hook.msg_live_off_title"), say("hook.msg_live_off", name=data["name"], length=length_words(language, data.get("seconds", 0))))\
            + link
    if kind == "chart_top":
        return (say("hook.msg_chart_title"),
                say("hook.msg_chart", name=data["name"], song=data["song"], chart=data["chart"], score=number(data["score"]),
                    before=data["before"], before_score=number(data["before_score"])),
                say("hook.link_chart"), f"/opendmtq/song.php?id={int(data['song_id'])}&chart={int(data['pattern'])}")
    if kind == "month_top":
        month = month_words(language, data["start"])
        # Ahead of the leader before, when that one is next now; the month's first leader; or the leader alone.
        if data.get("before"):
            sentence = say("hook.msg_month", name=data["name"], score=number(data["score"]), month=month, before=data["before"],
                           before_score=number(data["before_score"]))
        elif data.get("first"):
            sentence = say("hook.msg_month_first", name=data["name"], score=number(data["score"]), month=month)
        else:
            sentence = say("hook.msg_month_plain", name=data["name"], score=number(data["score"]), month=month)
        return say("hook.msg_month_title", month=month), sentence, say("hook.link_month"), "/opendmtq/ranking.php?sort=month"
    if kind == "quest_done":
        return (say("hook.msg_quest_title"), say("hook.msg_quest", name=data["name"], quest=data["quest_" + language]), say("hook.link_player"),
                f"/opendmtq/player.php?id={int(data['player'])}")
    if kind == "song_opened":
        # Three by name and how many more.
        sentence = say("hook.msg_opened_more", name=data["name"], songs=data["songs"], n=int(data["more"])) if data.get("more") \
            else say("hook.msg_opened", name=data["name"], songs=data["songs"])
        return say("hook.msg_opened_title"), sentence, say("hook.link_song"), f"/opendmtq/song.php?id={int(data['song_id'])}"
    if kind == "maint_on":
        return (say("hook.msg_maint_on_title"), say("hook.msg_maint_on", server=server, message=data.get("message") or songs.DEFAULT_MAINTENANCE),
                say("hook.link_site"), "/opendmtq/")
    if kind == "maint_off":
        return say("hook.msg_maint_off_title"), say("hook.msg_maint_off", server=server), say("hook.link_site"), "/opendmtq/"
    # The test message: what this chat takes, in the card's words.
    picked = [strings.text(language, EVENT_WORDS[e]) for e in EVENTS if e in data.get("events", [])]
    # In English the card's words start a sentence; in the list after a colon they start in lower case.
    if language == "en":
        picked = [w[:1].lower() + w[1:] for w in picked]
    return (say("hook.msg_test_title"), say("hook.msg_test", server=server, events=", ".join(picked)), say("hook.link_site"),
            "/opendmtq/")


def trimmed(data):
    """An event's data with the players' names as long as a message holds them (cut()), and the notice's message as long
    as the notice may be, and a bit."""
    data = dict(data, **{k: cut(data[k]) for k in ("name", "before") if data.get(k) is not None})
    if data.get("message"):
        data["message"] = str(data["message"])[:400]
    return data


def payload(chat, language, kind, data, at):
    """The body a chat takes for an event: an embed for Discord (no mention made of anyone), blocks for Slack (names as plain
    text, the fallback escaped)."""
    data = trimmed(data)
    title, sentence, link_words, path = words_of(language, kind, data)
    url = site_address() + path
    footer = strings.text(language, "hook.msg_footer", server=core.server_name())
    if chat == "discord":
        return {"embeds": [{"title": discord_text(title), "description": discord_text(sentence) + f"\n[{discord_text(link_words)}]({url})",
                            "url": url, "color": COLOURS.get(kind, 0x8CF23D), "footer": {"text": unmention(footer)},
                            "timestamp": datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()}],
                # Nobody is called, whatever the words hold: @everyone, @here, a role or a user.
                "allowed_mentions": {"parse": []}}
    # Slack: the words as plain text (nothing in them is read as markup, mentions or links), then the link. Its fallback
    # text, which Slack shows in notices and some chats show as the message, has the values escaped for Markdown.
    fallback_title, fallback_sentence, _, _ = words_of(language, kind, values_of(data, slack_value))
    return {"text": f"{fallback_title}: {fallback_sentence}",
            "blocks": [{"type": "section", "text": {"type": "plain_text", "text": unmention(f"{title}\n{sentence}"), "emoji": False}},
                       {"type": "context", "elements": [{"type": "mrkdwn", "text": f"<{url}|{slack_text(link_words)}> · {slack_text(footer)}"}]}]}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A webhook's address is the chat's own: one that sends elsewhere is not followed (a redirect would turn the POST into
    a GET to another address)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Requests without following redirects; the system's proxy settings as urllib reads them (for a chat reached through a
# proxy the system names: the proxy connects, by the name).
_opener = urllib.request.build_opener(_NoRedirect)

# HTTPS as urllib checks it by default: the system's authorities, and the certificate against the address's host name.
_TLS = ssl.create_default_context()


def _connect(found, timeout):
    """A connection to the first of `found` (getaddrinfo's answers, each with its port) that takes one: where the name led
    when post() looked at it, and nowhere else."""
    last = None
    for family, kind, proto, _, address in found:
        sock = socket.socket(family, kind, proto)
        try:
            # A time limit as urllib passes one (in seconds); its default object leaves the socket's own.
            if isinstance(timeout, (int, float)):
                sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as e:
            # The next address the name gave, if there is one.
            sock.close()
            last = e
    raise last or OSError("the name gave no address")


class _PinnedHTTP(http.client.HTTPConnection):
    """A connection to the addresses post() checked, the name not looked up again: a second answer could lead to the server
    itself (DNS rebinding). The name stays the request's Host."""

    def __init__(self, host, found=(), **kwargs):
        super().__init__(host, **kwargs)
        # getaddrinfo's answers for the address's host and port.
        self.found = found

    def connect(self):
        # To the checked addresses, never to the name looked up again.
        self.sock = _connect(self.found, self.timeout)


class _PinnedHTTPS(_PinnedHTTP):
    """The same over HTTPS: the chat's server told the name (SNI), and its certificate checked against the name."""

    default_port = http.client.HTTPS_PORT

    def connect(self):
        # The same connection, then TLS over it for the name (self.host is the address's host, never the number).
        self.sock = _TLS.wrap_socket(_connect(self.found, self.timeout), server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    """urllib's plain HTTP, its connection to the checked addresses."""

    def __init__(self, found):
        super().__init__()
        # The checked addresses each connection of this request goes to.
        self.found = found

    def http_open(self, req):
        # urllib's own request and answer, through a connection to those addresses.
        return self.do_open(functools.partial(_PinnedHTTP, found=self.found), req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """urllib's HTTPS, its connection to the checked addresses."""

    def __init__(self, found):
        super().__init__(context=_TLS)
        # The checked addresses each connection of this request goes to.
        self.found = found

    def https_open(self, req):
        # urllib's own request and answer, through a TLS connection to those addresses.
        return self.do_open(functools.partial(_PinnedHTTPS, found=self.found), req)


def post(url, body, timeout=TIMEOUT):
    """Sends one body to a chat. {"ok", "status", "code", "retry_after"}: whether it took it, the HTTP status (None without an
    answer), the kind of failure (FAIL_WORDS) and, when the chat asked to wait, for how many seconds."""
    # Where the name leads now: not to the server itself or its network link (a name can lead anywhere, and change). Looked
    # up once: the connection goes where this look found (_PinnedHTTP).
    parts = urllib.parse.urlsplit(url)
    try:
        found = socket.getaddrinfo(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as e:
        app.logger.warning("webhook: %s: %s", masked(url), e)
        return {"ok": False, "status": None, "code": "unreachable", "retry_after": None}
    if not LOOPBACK_OK and any(own_address(str(info[4][0])) or this_servers(str(info[4][0])) for info in found):
        return {"ok": False, "status": None, "code": "local", "retry_after": None}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json; charset=utf-8",
        # A name of its own: some chats refuse urllib's.
        "User-Agent": f"OpenDMTQ/{os.environ.get('OPENDMTQ_VERSION') or 'server'} (webhook)"})
    # Through a proxy the system names for this address (the environment's, as urllib reads it), the proxy connects, by the
    # name; otherwise this process does, to the addresses looked at above.
    proxied = bool(urllib.request.getproxies().get(parts.scheme)) and not urllib.request.proxy_bypass(parts.hostname or "")
    opener = _opener if proxied else urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}),
                                                                 _PinnedHTTPHandler(found), _PinnedHTTPSHandler(found))
    try:
        with opener.open(req, timeout=timeout) as answer:
            status = answer.status
            if 200 <= status < 300:
                return {"ok": True, "status": status, "code": None, "retry_after": None}
            # A redirect not followed comes back as an answer of its own.
            return {"ok": False, "status": status, "code": "redirect" if 300 <= status < 400 else "bad", "retry_after": None}
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read(4096)
        except OSError:
            raw = b""
        finally:
            e.close()
        if status == 429:
            # Discord says how long in its body (seconds, a fraction too), Slack and others in Retry-After.
            wait = None
            try:
                wait = float(json.loads(raw or b"{}").get("retry_after"))
            except (ValueError, TypeError, AttributeError):
                pass
            if wait is None:
                try:
                    wait = float(e.headers.get("Retry-After", ""))
                except (TypeError, ValueError):
                    wait = None
            return {"ok": False, "status": 429, "code": "limited", "retry_after": max(1.0, min(wait or 10.0, 600.0))}
        code = {404: "gone", 401: "refused", 403: "refused"}.get(status)
        if code is None:
            code = "redirect" if 300 <= status < 400 else ("server" if status >= 500 else "bad")
        return {"ok": False, "status": status, "code": code, "retry_after": None}
    except (TimeoutError, OSError, ValueError, urllib.error.URLError, http.client.HTTPException) as e:
        # No answer at all: the time ran out, or the chat could not be reached.
        reason = getattr(e, "reason", e)
        timed_out = isinstance(e, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason)
        app.logger.warning("webhook: %s: %s", masked(url), reason)
        return {"ok": False, "status": None, "code": "timeout" if timed_out else "unreachable", "retry_after": None}


def note_result(hook, result):
    """How a message to a webhook went, on the webhook: when the last one went through, or the last failure. A chat that
    asked to wait (429) failed nothing: the message waits, and the card counts it."""
    if result["code"] == "limited":
        return
    with connect() as con:
        if result["ok"]:
            # Through: the failure before it is over.
            con.execute("UPDATE Webhook SET ok_at = ?, fail_at = NULL, fail_code = NULL, fail_status = NULL WHERE id = ?", (int(time.time()), hook))
        else:
            con.execute("UPDATE Webhook SET fail_at = ?, fail_code = ?, fail_status = ? WHERE id = ?",
                        (int(time.time()), result["code"], result["status"], hook))


# ------------------------------------------------------------------------------ what the loop follows

def forget_state(con):
    """The loop's memory gone (the last webhook deleted, the first added, a restore): its next look starts from the present,
    sending nothing of the past. In the caller's transaction."""
    con.execute("DELETE FROM WebhookState")
    con.execute("DELETE FROM WebhookTop")
    con.execute("DELETE FROM WebhookMessage")


def read_state(con):
    """What the loop knew at its last look, or None before its first."""
    row = con.execute("SELECT value FROM WebhookState WHERE name = 'state'").fetchone()
    try:
        state = json.loads(row[0]) if row else None
    except ValueError:
        state = None
    return state if isinstance(state, dict) and isinstance(state.get("rev"), int) else None


def has_playlog(con):
    """True when the play log is there (the migrations make it before any part starts): the layer's catalogue."""
    return con.table_exists("PlayLog")


# The #1 of one chart as the site's leaderboard orders it (site.board(): the score, then the accuracy, then the older
# account), among players with an account, the server's own check account left out.
TOP_OF = f"""SELECT p.user_id, p.score, p.judgement, m.nickname FROM Play p JOIN ({core.PLAYER_ROWS}) m ON m.guid = p.user_id
              WHERE p.pattern_id = ? ORDER BY p.score DESC, p.judgement DESC, p.user_id ASC LIMIT 1"""
# The next after one player: who was #1 before them.
NEXT_OF = f"""SELECT p.user_id, p.score, p.judgement, m.nickname FROM Play p JOIN ({core.PLAYER_ROWS}) m ON m.guid = p.user_id
               WHERE p.pattern_id = ? AND p.user_id != ? ORDER BY p.score DESC, p.judgement DESC, p.user_id ASC LIMIT 1"""
# Every chart's #1 at once, for the loop's first look.
ALL_TOPS = f"""SELECT pattern_id, user_id, score, judgement FROM (
                   SELECT p.pattern_id, p.user_id, p.score, p.judgement,
                          ROW_NUMBER() OVER (PARTITION BY p.pattern_id ORDER BY p.score DESC, p.judgement DESC, p.user_id ASC) AS place
                     FROM Play p JOIN ({core.PLAYER_ROWS}) m ON m.guid = p.user_id WHERE p.pattern_id IS NOT NULL) AS ranked
                WHERE place = 1"""


def on_air(con, now):
    """Who is on air now, as the site shows it (site.live_now()): {guid: {"rec", "name", "song", "chart", "began"}}. rec is
    the recording the server makes of it now (the moment it began), from the stream's own file, or 0 while there is none:
    the server holds a new one back for a while after a quick end and start, and goes on unrecorded when it cannot make
    one. began: when the site counts the broadcast from (its recording's start), or now without a recording."""
    out = {}
    for p in site.live_now(con):
        guid = int(p["player"])
        # The recording it goes into now, from the recordings' folders (none of the live view's own files).
        rec = site.live_rec_current(guid)
        # The site counts the broadcast's seconds from its recording; without one it says none.
        seconds = int(p.get("seconds") or 0)
        out[guid] = {"rec": rec, "name": p["name"], "song": p.get("song"), "chart": p.get("chart"),
                     "began": int(now) - seconds if seconds else int(now)}
    return out


def maintenance_now():
    """The maintenance notice now: {"on", "id" (its last change's number), "at" (when that change was made), "message"}."""
    on, message = songs.maintenance()
    stamp = songs.maintenance_stamp() or {}
    return {"on": bool(on), "id": int(stamp.get("id") or 0), "at": int(stamp.get("at") or 0), "message": message if on else ""}


def month_leader(con, start):
    """This month's first two as the site's This month ranking ranks them, from start: [{"id", "name", "score"}]."""
    if not has_playlog(con):
        return []
    return site.month_players(con, start, 2 ** 63 - 1, shown=2)


def mark_of(con, cursor):
    """The play under the id cursor as a look leaves it (when, who, which chart), or None for none: the next look sees by it
    whether the log changed under the cursor (that play deleted, its id given again to a newer one)."""
    row = con.execute("SELECT played_at, user_id, pattern_id FROM PlayLog WHERE id = ?", (cursor,)).fetchone() if cursor else None
    return [row[0], row[1], row[2]] if row else None


def read_plays(con, state):
    """The plays since the last look, in the order they were saved, BATCH at most. By their ids after the cursor; but when
    the play the last look read last is gone or another (the newest plays deleted, a player's records reset or a year-old
    log emptied, and the log giving their ids again to newer plays), by their time: those saved since the last look."""
    if not has_playlog(con):
        return []
    cursor, mark = int(state.get("cursor") or 0), state.get("mark")
    if cursor and mark is not None and mark_of(con, cursor) != mark:
        # A little before the last look, for a clock a second apart: a play read twice makes no second message (each
        # event's key is its own).
        return con.execute("SELECT id, user_id, pattern_id, score, played_at FROM PlayLog WHERE played_at >= ? ORDER BY id LIMIT ?",
                           (int(state.get("at") or 0) - 2, BATCH)).fetchall()
    return con.execute("SELECT id, user_id, pattern_id, score, played_at FROM PlayLog WHERE id > ? ORDER BY id LIMIT ?",
                       (cursor, BATCH)).fetchall()


def refresh_tops(con, guid):
    """A player's best scores gone (reset or deleted on the Players page, in con's transaction): every chart whose #1 the
    loop knew as theirs knows its #1 as it is now, so that the next to take it is told of as taking it from that one. Under
    the webhooks' guard too (the loop's look waits for it)."""
    for tx in con.attempts(GUARD):
        with tx:
            refresh_tops_now(tx, guid)


def refresh_tops_now(con, guid):
    """refresh_tops()'s statements, in the caller's transaction."""
    for (pattern,) in con.execute("SELECT pattern_id FROM WebhookTop WHERE user_id = ?", (int(guid),)).fetchall():
        top = con.execute(TOP_OF, (core.CHECK_UDID, pattern)).fetchone()
        if top is None:
            con.execute("DELETE FROM WebhookTop WHERE pattern_id = ?", (pattern,))
        else:
            con.execute("UPDATE WebhookTop SET user_id = ?, score = ?, judgement = ? WHERE pattern_id = ?",
                        (int(top["user_id"]), int(top["score"] or 0), top["judgement"], pattern))


def present(con, now):
    """The state of things now, for the loop's first look: how far the play log goes, this month's #1, who is on air, the
    maintenance notice; and every chart's #1 (returned beside it)."""
    cursor = con.execute("SELECT COALESCE(MAX(id), 0) FROM PlayLog").fetchone()[0] if has_playlog(con) else 0
    start = site.month_start()
    board = month_leader(con, start)
    air = {str(g): broadcast(p, now) for g, p in on_air(con, now).items()}
    tops = [tuple(r) for r in con.execute(ALL_TOPS, (core.CHECK_UDID,)).fetchall()]
    # A start of its own (gen): a look begun from an earlier start, before the loop forgot it (the last webhook deleted, a
    # restore), writes nothing into this one, whatever its number.
    state = {"gen": secrets.token_hex(8), "rev": 0, "cursor": int(cursor), "mark": mark_of(con, int(cursor)) if cursor else None, "at": int(now),
             "month": {"start": start, "leader": board[0]["id"] if board else None}, "air": air, "maint": maintenance_now(),
             # Up to which moment the quests done and the songs opened are read (look_goals()).
             "goals": int(now)}
    return state, tops


def broadcast(p, now):
    """A broadcast as the loop keeps it, from the first look that saw it on air (on_air()'s p): when it began, its first
    recording (0 until there is one), who, and when a look last saw it on air."""
    return {"began": int(p["began"]), "rec": int(p["rec"]), "name": p["name"], "seen": int(now)}


def ended(guid, was, now):
    """A broadcast's end as its message tells it: who, its first recording (to watch it again; 0 for none), and how long it
    ran, from its start to the last look that saw it on air."""
    return {"player": int(guid), "name": was["name"], "rec": int(was.get("rec") or 0),
            "seconds": max(0, int(was.get("seen", now)) - int(was.get("began", now)))}


def look(con, state, now):
    """What the plays since the last look (state) made, read without writing anything, from one moment of the database
    (the caller's read transaction): the charts' and the month's new #1s, [(kind, key, data, when it happened)], with the
    state and the charts' #1s to keep (look_live() adds who is on air and the notice). Each event's key is the same whoever looks, so that a message is queued once."""
    events, tops = [], {}
    new = json.loads(json.dumps(state))
    # The plays since the last look, in the order they were saved; the cursor and its mark at the last of them.
    plays = read_plays(con, state)
    if plays:
        new["cursor"] = int(plays[-1]["id"])
        new["mark"] = [plays[-1]["played_at"], plays[-1]["user_id"], plays[-1]["pattern_id"]]
    # When this look was: the next reads by time from here when the log changed under its cursor.
    new["at"] = int(now)
    # The charts they were on, with who played each.
    touched = {}
    for p in plays:
        if p["pattern_id"] is not None and p["user_id"] is not None:
            touched.setdefault(int(p["pattern_id"]), set()).add(int(p["user_id"]))
    # The song list only when a chart was played, read once: a look with nothing new reads no file.
    songs = site.song_list() if touched else []
    charts, by_id = (site.chart_map(songs), site.songs_by_id(songs)) if touched else ({}, {})
    for pattern, players in touched.items():
        current = con.execute(TOP_OF, (core.CHECK_UDID, pattern)).fetchone()
        known = con.execute("SELECT user_id, score, judgement FROM WebhookTop WHERE pattern_id = ?", (pattern,)).fetchone()
        if current is None:
            tops[pattern] = None
            continue
        holder = int(current["user_id"])
        # The best scores are read as they are now, past this look's share of the plays: a holder whose play this look has
        # not read yet is not known as the holder until a look reads it, which then tells of it. Known so: the holder
        # before, the same holder (their own record), or a holder who played in this look's share.
        if known is None and holder not in players:
            continue
        if known is not None and holder != int(known["user_id"]) and holder not in players:
            continue
        tops[pattern] = (holder, int(current["score"] or 0), current["judgement"])
        # A chart nobody held before (its first clear) has nobody to take its #1 from; the same player again is their own
        # record.
        if known is None or int(known["user_id"]) == holder:
            continue
        # Who it was taken from: the #1 the loop knew, still there with the score it held. A #1 gone otherwise (their
        # scores reset, their player deleted) was taken from nobody.
        before = con.execute(NEXT_OF, (core.CHECK_UDID, pattern, int(current["user_id"]))).fetchone()
        if before is None or int(before["user_id"]) != int(known["user_id"]) or int(before["score"] or 0) < int(known["score"]):
            continue
        info = site.chart_info(pattern, charts, by_id)
        # A chart the server's song list no longer has is no news either, nor one of a song the owner hid from players:
        # its name stays off the chat as it stays off the site.
        if info["song"] is None or by_id[info["song"]].get("hidden_yn", "N") == "Y":
            continue
        guid = int(current["user_id"])
        # When it was taken: the holder's last play of this chart in this look's share.
        taken = max(int(p["played_at"] or 0) for p in plays if p["pattern_id"] == pattern and p["user_id"] == guid)
        events.append(("chart_top", f"chart_top:{pattern}:{guid}:{int(current['score'] or 0)}:{current['judgement']}",
                       {"player": guid, "name": site.player_name(current["nickname"], guid), "pattern": pattern, "song_id": info["song"],
                        "song": info["title"], "chart": info["chart_name"], "score": int(current["score"] or 0),
                        "before_player": int(before["user_id"]), "before": site.player_name(before["nickname"], before["user_id"]),
                        "before_score": int(before["score"] or 0)}, taken))
    # This month's #1, once someone played this month: whoever leads now, against whom the loop knew to lead.
    start = site.month_start()
    month_plays = [p for p in plays if int(p["played_at"] or 0) >= start]
    if month_plays or new["month"].get("start") != start:
        known = new["month"].get("leader") if new["month"].get("start") == start else None
        board = month_leader(con, start) if month_plays else []
        leader = board[0] if board else None
        players = {int(p["user_id"]) for p in month_plays if p["user_id"] is not None}
        # A new leader who played in this look's share of the plays took it; the first of a new month too. One whose plays
        # this look has not read yet (the board is read as it is now) leads from the look that reads them, which tells of
        # it: until then the leader the loop knew stays.
        if leader and leader["id"] != known and leader["id"] in players:
            before = next((b for b in board[1:] if b["id"] == known), None) if known is not None else None
            # The one before: the runner-up now, when that is the leader the loop knew.
            # When it was taken: the leader's last play of the month in this look's share.
            taken = max(int(p["played_at"] or 0) for p in month_plays if p["user_id"] == leader["id"])
            events.append(("month_top", f"month_top:{start}:{leader['id']}:{leader['score']}",
                           {"player": leader["id"], "name": leader["name"], "score": leader["score"], "start": start, "first": known is None,
                            "before": before["name"] if before else None, "before_score": before["score"] if before else None}, taken))
            new["month"] = {"start": start, "leader": leader["id"]}
        elif leader and leader["id"] != known:
            new["month"] = {"start": start, "leader": known}
        else:
            new["month"] = {"start": start, "leader": leader["id"] if leader else known}
    return events + look_goals(con, new, now), new, tops


# A row of a quest done or a song opened is read once it is this old, in seconds: one of the same moment that another save is still
# writing is read with it then.
SETTLED = 2


def look_goals(con, new, now):
    """The quests done and the closed songs opened since the last look, into new: [(kind, key, data, when it happened)]. The moment read
    up to is the last one with any, so that a look with nothing new keeps nothing."""
    # A state of an earlier release has none: from now on.
    since, until = int(new.setdefault("goals", int(now))), int(now) - SETTLED
    done = con.execute("SELECT guid, quest_id, round, done_at FROM PlayerQuest WHERE done_at > ? AND done_at <= ? ORDER BY done_at, guid, quest_id LIMIT ?",
                       (since, until, BATCH)).fetchall()
    # What opened by its lock's rules, a payment, a quest or a mail; not what an admin settled by hand, whatever is behind it. Only while a lock is on it: a song given
    # that was open to everybody is no news.
    opened = con.execute("""SELECT o.guid, o.kind, o.target, o.at FROM PlayerOpen o JOIN PlayLock l ON l.kind = o.kind AND l.target = o.target
                             WHERE o.at > ? AND o.at <= ? AND o.state <> '' AND o.hand = '' AND o.kind <> 'item' ORDER BY o.at, o.guid, o.kind, o.target LIMIT ?""",
                         (since, until, BATCH)).fetchall()
    if not done and not opened:
        return []
    # Both up to the same moment: where one was cut at BATCH, the rest of the other waits with it.
    last = min([rows[-1][3] for rows in (done, opened) if len(rows) == BATCH] or [max(rows[-1][3] for rows in (done, opened) if rows)])
    new["goals"] = int(last)
    known = goals.Known(con)
    names = {int(r[0]): r[1] for r in con.execute(f"SELECT guid, nickname FROM ({core.PLAYER_ROWS}) AS p WHERE guid > 0", (core.CHECK_UDID,)).fetchall()}
    events = []
    for guid, quest, around, at in done:
        said = known.names["quests"].get(quest)
        if at <= last and said and guid in names:
            events.append(("quest_done", f"quest_done:{quest}:{around}:{guid}",
                           {"player": int(guid), "name": site.player_name(names[guid], guid), "quest_ko": said["ko"], "quest_en": said["en"]}, int(at)))
    # What opened for a player at one moment is one message: forty songs at a level are one thing that happened.
    together = {}
    for guid, kind, target, at in opened:
        song = known.charts.get(target, (None,))[0] if kind == "chart" else target
        if at <= last and guid in names and song in known.songs and song not in known.hidden:
            together.setdefault((int(guid), int(at)), []).append((known.target(kind, target)["en"], int(song)))
    for (guid, at), found in together.items():
        events.append(("song_opened", f"song_opened:{guid}:{at}",
                       {"player": guid, "name": site.player_name(names[guid], guid), "songs": ", ".join(title for title, _ in found[:3]), "more": max(0, len(found) - 3),
                        "song_id": found[0][1]}, at))
    return events


def look_live(con, new, now):
    """Who is on air and the maintenance notice since the last look, into new (the state look() made): [(kind, key, data,
    when it happened)]. Apart from look()'s one moment of the database: who is on air asks the broadcasts' settings
    through a connection of its own, which would wait on look()'s while a disk without write-ahead logging is written to."""
    events = []
    # Who is on air. A broadcast is a player on air, from the first look that sees them until they have been off air for
    # OFF_AIR seconds: whatever its recordings do meanwhile (none for a while, a new one each hour, a new one after a short
    # drop), it is one start and one end. Its key is when it began, as the look that first saw it kept it.
    air_now = on_air(con, now)
    air = new.get("air", {})
    for guid, p in air_now.items():
        was = air.get(str(guid))
        if was is None:
            started = air[str(guid)] = broadcast(p, now)
            events.append(("live_on", f"live_on:{guid}:{started['began']}", {"player": guid, "name": p["name"], "song": p["song"],
                                                                             "chart": p["chart"], "rec": p["rec"]}, started["began"]))
            continue
        # The same broadcast, seen now: its end counts from the last look that saw it. Its first recording is the one it
        # is watched again from, kept once there is one.
        was.update(seen=int(now), name=p["name"])
        if not was.get("rec") and p["rec"]:
            was["rec"] = p["rec"]
    for guid in list(air):
        # Off air for OFF_AIR seconds: ended. One on air at the loop's first look ends too, though its start was before.
        if int(guid) not in air_now and now - int(air[guid].get("seen", now)) >= OFF_AIR:
            was = air.pop(guid)
            # It ended when a look last saw it on air.
            events.append(("live_off", f"live_off:{guid}:{was['began']}", ended(int(guid), was, now), int(was.get("seen", now))))
    new["air"] = air
    # The maintenance notice turned on or off since the last look.
    maint = maintenance_now()
    if maint["on"] != bool(new.get("maint", {}).get("on")):
        kind = "maint_on" if maint["on"] else "maint_off"
        # When the owner turned it on or off, as its change was noted.
        events.append((kind, f"{kind}:{maint['id'] or int(now)}", {"message": maint["message"]}, int(maint.get("at") or now)))
    new["maint"] = maint
    return events


def write(con, state, events, new, tops, now):
    """Queues the events for every webhook that takes them and keeps the new state, in one transaction under the
    webhooks' guard, unless the state the look began from is no longer the one kept: another process wrote since (it
    found the same, and nothing is done here), or the loop forgot it and took a new start (its gen). Returns how many
    messages were queued."""

    def work(tx):
        """The queue and the state, whole or not at all; run again from its start on a lost deadlock."""
        kept = read_state(tx)
        if kept is None or kept.get("gen") != state.get("gen") or kept["rev"] != state["rev"]:
            return 0
        rev = state["rev"]
        queued = 0
        hooks = [(int(h["id"]), h["events"].split(",")) for h in tx.execute("SELECT id, events FROM Webhook").fetchall()]
        for kind, key, data, at in events:
            # News as old as what it tells: older than GIVE_UP (the admin service was away), it is no news now.
            if at < now - GIVE_UP:
                continue
            for hook, wanted in hooks:
                if kind in wanted:
                    # Queued with the time of what it tells, which the giving up counts from.
                    tx.execute("INSERT OR IGNORE INTO WebhookMessage (hook, key, kind, event, made_at, next_at) VALUES (?, ?, ?, ?, ?, ?)",
                               (hook, key, kind, json.dumps(data, ensure_ascii=False), int(at), now))
                    queued += tx.changes()
        for pattern, top in tops.items():
            if top is None:
                tx.execute("DELETE FROM WebhookTop WHERE pattern_id = ?", (pattern,))
            else:
                tx.execute("INSERT OR REPLACE INTO WebhookTop (pattern_id, user_id, score, judgement) VALUES (?, ?, ?, ?)", (pattern,) + top)
        # The same number however many times the work runs: the one after the state the look began from.
        new["rev"] = rev + 1
        tx.execute("INSERT OR REPLACE INTO WebhookState (name, value) VALUES ('state', ?)", (json.dumps(new, ensure_ascii=False),))
        return queued

    return con.write(GUARD, work)


def unchanged(state, new):
    """True when a look's new state says nothing the kept one does not: the same as it but for when the look was and the
    number the next write gives it."""
    return {k: v for k, v in new.items() if k not in ("at", "rev")} == {k: v for k, v in state.items() if k not in ("at", "rev")}


def detect(now=None):
    """One look at what happened, queued for the webhooks that take it. With no webhook, nothing is followed. The first look
    (or the first after the loop forgot, at a restore) takes the present as its start. Returns how many messages it
    queued."""
    now = time.time() if now is None else now
    with connect() as con:
        if not has_table(con) or not con.execute("SELECT 1 FROM Webhook").fetchone():
            return 0
        state = read_state(con)
        if state is None:
            start, tops = present(con, now)

            def first(tx):
                """The loop's start, under the webhooks' guard: another process's that came first stays."""
                if read_state(tx) is None:
                    tx.execute("DELETE FROM WebhookTop")
                    tx.executemany("INSERT INTO WebhookTop (pattern_id, user_id, score, judgement) VALUES (?, ?, ?, ?)", tops)
                    tx.execute("INSERT OR REPLACE INTO WebhookState (name, value) VALUES ('state', ?)", (json.dumps(start, ensure_ascii=False),))

            con.write(GUARD, first)
            return 0
        # The plays and the best scores they made, read from one moment of the database; then who is on air and the notice.
        with one_moment(con):
            events, new, tops = look(con, state, now)
        events += look_live(con, new, now)
        # Nothing happened since the look that wrote last (no play, nobody on air or off it, the notice as it was): nothing
        # to keep, and no write every few seconds on a server where nothing goes on. The next look reads on from the same.
        if not events and not tops and unchanged(state, new):
            return 0
        return write(con, state, events, new, tops, now)


# ------------------------------------------------------------------------------ the sending

def claim(con, me, now):
    """The next message due, taken by this process (me) to be sent, in one transaction under the webhooks' guard: it is
    "sending" from then on, and no process sends it again whatever happens (at most once: a process that stopped after the
    chat took it and before it noted so must not send it twice). First the messages too old to send are given up and
    counted on their webhooks, one still being sent CLAIM seconds on is lost (its process stopped), and what ended a day ago
    leaves the table. None when nothing is due."""

    def work(tx):
        """The look and the claim, whole: the row claimed, or None."""
        old = tx.execute("SELECT hook, COUNT(*) FROM WebhookMessage WHERE state = 'waiting' AND made_at < ? GROUP BY hook",
                         (int(now) - GIVE_UP,)).fetchall()
        dropped.clear()
        for hook, n in old:
            tx.execute("UPDATE Webhook SET gave_up = gave_up + ? WHERE id = ?", (n, hook))
            dropped.append((hook, n))
        tx.execute("UPDATE WebhookMessage SET state = 'dropped', done_at = ? WHERE state = 'waiting' AND made_at < ?", (int(now), int(now) - GIVE_UP))
        # Being sent for longer than any send takes: its process stopped. Never sent again (the chat may have it); the claim
        # stays, so that a send that does end still notes how it went.
        tx.execute("UPDATE WebhookMessage SET state = 'failed', done_at = ? WHERE state = 'sending' AND claim_until < ?",
                   (int(now), math.ceil(now)))
        tx.execute("DELETE FROM WebhookMessage WHERE state NOT IN ('waiting', 'sending') AND done_at < ?", (int(now) - KEEP_DONE,))
        row = tx.execute("""SELECT m.id, m.hook, m.kind, m.event, m.made_at, m.tries, w.url, w.kind AS chat, w.lang
                              FROM WebhookMessage m JOIN Webhook w ON w.id = m.hook
                             WHERE m.state = 'waiting' AND m.next_at <= ?
                             ORDER BY m.id LIMIT 1""", (now,)).fetchone()
        if row:
            tx.execute("UPDATE WebhookMessage SET state = 'sending', claim = ?, claim_until = ? WHERE id = ?", (me, int(now) + CLAIM, row["id"]))
        return row

    # The messages given up by this look, by their webhook (for the figures, once the claim is kept).
    dropped = []
    row = con.write(GUARD, work)
    for hook, n in dropped:
        chat = con.value("SELECT url FROM Webhook WHERE id = ?", (hook,))
        for _ in range(int(n)):
            metrics.webhook_send(kind_of(chat) if chat else "slack", "dropped")
    return row


def settle(con, row, me, result, now):
    """A message this process took (claim()) and sent, its end: sent; or waiting again for its next try after its wait (the
    chat's own when it asked for one), its webhook's other messages after it, so that they keep their order; or stopped (the
    webhook gone, refused, the message refused, the last wait over). Only a message this process holds."""
    if result["ok"]:
        con.execute("UPDATE WebhookMessage SET state = 'sent', done_at = ?, claim = NULL WHERE id = ? AND claim = ?", (int(now), row["id"], me))
        return
    stop = result["code"] in ("gone", "refused", "bad", "redirect", "local") or (result["code"] != "limited" and row["tries"] + 1 > len(BACKOFF))
    if stop:
        con.execute("UPDATE WebhookMessage SET state = 'failed', done_at = ?, claim = NULL, tries = tries + 1 WHERE id = ? AND claim = ?",
                    (int(now), row["id"], me))
        return
    # A chat that asked to wait (429) gets its wait, and it is no try: such a message waits until it is half an hour old,
    # given up and counted then. Any other failure is a try, and the next waits as long as BACKOFF says.
    limited = result["code"] == "limited"
    wait = result["retry_after"] if limited else BACKOFF[row["tries"]]
    # To the fraction of a second: a chat that asks for 2.5 seconds gets them, no more.
    due = now + wait
    con.execute("UPDATE WebhookMessage SET state = 'waiting', next_at = ?, claim = NULL, claim_until = NULL, tries = tries + ? "
                "WHERE id = ? AND claim = ?", (due, 0 if limited else 1, row["id"], me))
    # The webhook's later messages wait as long: a chat hears of things in the order they happened.
    con.execute("UPDATE WebhookMessage SET next_at = MAX(next_at, ?) WHERE hook = ? AND state = 'waiting' AND id != ?", (due, row["hook"], row["id"]))


def deliver(now=None, me=None):
    """Sends what is due, SEND_AT_ONCE at most and SEND_PER_CHAT to one webhook, each claimed first. Returns how many went
    through."""
    me = me or f"{os.getpid()}-{secrets.token_hex(4)}"
    sent, per_chat = 0, {}
    with connect() as con:
        # No message at all, waiting, being sent or ended within the day the table keeps one: nothing to send or tidy, and
        # no write lock taken every few seconds for it.
        if not has_table(con) or not con.execute("SELECT 1 FROM WebhookMessage LIMIT 1").fetchone():
            return 0
        for _ in range(SEND_AT_ONCE):
            at = time.time() if now is None else now
            row = claim(con, me, at)
            if row is None:
                break
            per_chat[row["hook"]] = per_chat.get(row["hook"], 0) + 1
            try:
                data = json.loads(row["event"])
            except ValueError:
                data = {}
            # The chat's format by its address as it is read now (kind_of), whatever was kept when it was added.
            result = post(row["url"], payload(kind_of(row["url"]), row["lang"], row["kind"], data, row["made_at"]))
            settle(con, row, me, result, time.time() if now is None else now)
            note_result(row["hook"], result)
            # In the figures by the chat's format: through, or not this time.
            metrics.webhook_send(kind_of(row["url"]), "sent" if result["ok"] else "failed")
            sent += 1 if result["ok"] else 0
            # Enough for one chat at one look: the next look goes on.
            if per_chat[row["hook"]] >= SEND_PER_CHAT:
                con.execute("UPDATE WebhookMessage SET next_at = MAX(next_at, ?) WHERE hook = ? AND state = 'waiting'",
                            (at + EVERY, row["hook"]))
        return sent


def run_once(now=None):
    """One turn of the loop: a look, then the sending."""
    detect(now)
    return deliver(now)


# The loop itself is the worker's (opendmtq_tools/worker.py): one at a time for the whole server, by its lease, inside this
# service on one PC. It calls run_once() every EVERY seconds.


# ------------------------------------------------------------------------------ the card

# What a refused Add had typed, for the page it comes back to: once, ten minutes at most, kept on the server for that one
# page (ShownOnce, kind hooks_typed: any replica draws it; the address is a secret, never in the browser's cookie), the
# session holding only the way to it.
TYPED = "hooks_typed"


def keep_typed(values):
    """Keeps what the add form sent for the next drawing of the card in this session (nothing while the database cannot
    keep it: the form is then drawn empty)."""
    try:
        with connect() as con:
            session[TYPED] = shared.keep_once(con, TYPED, values)
    except DB_ERRORS:
        session.pop(TYPED, None)


def take_typed():
    """What keep_typed() kept for this session, once; None when there is nothing (or it is older than ten minutes)."""
    if not has_request_context():
        return None
    token = session.pop(TYPED, "")
    if not token:
        return None
    try:
        with connect() as con:
            return shared.take_once(con, TYPED, token)
    except DB_ERRORS:
        return None


@notices.card("hooks")
def hooks_card():
    """The Notices page's Discord and Slack card: every webhook, and what the form to add one offers (with what a refused
    one had typed)."""
    try:
        items, broken = listing(), False
    except DB_ERRORS:
        items, broken = [], True
    for h in items:
        # How long ago, in the page's words.
        h["sent_ago"] = ago(h["last_sent"]) if h["last_sent"] else ""
        h["made_ago"] = ago(h["made_at"])
        if h["last_failure"]:
            h["last_failure"]["ago"] = ago(h["last_failure"]["at"])
    return {"chats": items, "broken": broken, "events": EVENTS, "defaults": DEFAULT_EVENTS, "event_words": EVENT_WORDS,
            "languages": LANGUAGES, "language_words": LANGUAGE_WORDS, "language": core.lang(), "url_max": URL_MAX,
            "typed": take_typed()}


def back():
    """The page again, at the card."""
    return redirect(url_for("maintenance_page") + "#hooks")


@app.route(BASE + "/webhooks", methods=["POST"])
def webhook_new():
    """The card's form: a webhook added. A refused one comes back to the page with what was typed, and why: by a redirect,
    as a form sent in place (admin.js) needs the page's own address back."""
    url, language, events = request.form.get("url", ""), request.form.get("language", core.lang()), request.form.getlist("event")
    try:
        made = add(url, language, events)
    except Refused as e:
        flash(e.words, e.tone)
        keep_typed({"url": url[:URL_MAX], "language": language, "events": events})
        return back()
    flash(t("hook.added", address=made["address"]), "ok")
    return back()


@app.route(BASE + "/webhooks/<int:hook>", methods=["POST"])
def webhook_action(hook):
    """A webhook's buttons: save (its language and events), test, delete."""
    action = request.form.get("action", "")
    try:
        if action == "save":
            done = change(hook, request.form.get("language"), request.form.getlist("event"))
            flash(t("hook.saved", address=done["address"]), "ok")
        elif action == "test":
            result = send_test(hook)
            flash(result["message"] if result["sent"] else t("hook.test_failed", why=result["message"]), "ok" if result["sent"] else "bad")
        elif action == "delete":
            flash(t("hook.deleted", address=delete(hook)), "ok")
    except Refused as e:
        flash(e.words, e.tone)
    return back()
