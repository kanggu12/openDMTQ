"""The admin pages and their API on MySQL, MariaDB and PostgreSQL answer as on SQLite (ADM-410, API-300): the same
made-up server's data in a SQLite database and in the run's network database (OPENDMTQ_TEST_DATABASE_URL, as
tests/data/run.sh and CI's db job set it), the same script of requests on both (every read route of the API; every change
the pages and the API make, in the same order: accounts, tokens, the notice, maintenance, the game's settings and a
player's state, locks, quests and mails, a ban, broadcasts, the recordings' limits, webhooks and their loop, backups, a restore, a player's reset
and deletion; every read again after them), and every answer compared once what differs by nature (the moment it is
now, ids and secrets made at random, a backup's time in its name and its bytes) is set aside. The pages draw from the
same functions; a few are asked on both and their words compared. Skipped without a network database.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time
import unittest
from unittest import mock

from tests.test_admin import HAVE_FLASK, Install
from tests.test_data_common import backend_settings, empty_tables, make_schema
from tests.test_data_move import put_provider

if HAVE_FLASK:
    from opendmtq_tools import admin
    from opendmtq_tools.data import db as dbm

V1 = "/opendmtq/api/v1"
# The made-up server: players 7 (Sena, two phones), 8 (Yuna), 9 (no name yet) and the server's check account; their
# bests and plays as the game saves them, two of them with the keyboard; their devices; a catalog's equipment; a song
# list of two songs and three charts.
T0 = 1_790_000_000
MEMBERS = [(7, "Sena", "7", "acc-7", "phone-a"), (8, "Yuna", "8", "acc-8", "phone-b"), (9, "", "9", "acc-9", "phone-c"),
           (10, "check", "10", "acc-10", "opendmtq-check"), (11, "Sena", "7", "acc-7", "phone-d")]
PLAYS = [(11, 7, 900000, "S", "Y", "N", 950, 1), (12, 7, 800000, "A", "N", "N", 900, 0), (11, 8, 700000, "B", "N", "N", 850, 0),
         (21, 8, 700000, "B", "N", "N", 800, 0), (21, 9, 650000, "C", "N", "N", 700, 1)]
LOG = [(7, 11, 900000, "S", 950, 1, T0 + 10, 1), (7, 12, 800000, "A", 900, 1, T0 + 20, 0), (8, 11, 700000, "B", 850, 1, T0 + 30, 0),
       (8, 21, 700000, "B", 800, 1, T0 + 40, 0), (9, 21, 650000, "C", 700, 1, T0 + 50, 1), (8, 11, 600000, "C", 800, 0, T0 + 60, 0)]
SONGS = [{"song_id": 1, "name": "paperplanes", "full_name": "Paper Planes", "artist_name": "Ann", "genre": "Pop",
          "song_patterns": [{"pattern_id": 11, "line": 3, "signature": 1, "difficulty": 3},
                            {"pattern_id": 12, "line": 5, "signature": 2, "difficulty": 7}]},
         {"song_id": 2, "name": "neonrain", "full_name": "Neon Rain", "artist_name": "Bo", "genre": "Rock",
          "song_patterns": [{"pattern_id": 21, "line": 4, "signature": 3, "difficulty": 9}]}]
CATALOG = {"items": [100001], "products": {}, "gear": {"C": [[100001, "Yellowish"], [100002, "Blue"]]},
           "names": {"en": {"100001": "Yellowish"}}}

# Every read route of the API this script asks (each with what it takes in its address).
READS = ["/status/activity", "/players", "/players/7", "/players/8/game", "/players/download", "/bans", "/game",
         "/accounts", "/tokens", "/notice", "/maintenance", "/webhooks", "/broadcasts", "/recordings",
         "/recordings/limits", "/backups/auto", "/logs/plays", "/logs/plays?player=7", "/logs/plays/download",
         "/logs/changes", "/songs", "/site/home", "/site/songs", "/site/songs/1", "/site/charts/11/ranking",
         "/site/rankings", "/site/rankings?sort=s_count", "/site/rankings?sort=perfect", "/site/rankings/month",
         "/site/players/7", "/site/players/7/records", "/site/plays/recent", "/site/plays/recent?records=1",
         "/site/live", "/game/locks", "/game/prices", "/game/choices", "/game/quests", "/game/mails", "/players/7/locks",
         "/players/7/quests", "/players/7/mails"]
# The pages asked on both, whose words are compared.
PAGES = ["/opendmtq/admin/players", "/opendmtq/admin/players/7", "/opendmtq/admin/accounts",
         "/opendmtq/admin/logs?tab=plays", "/opendmtq/admin/logs?tab=changes", "/opendmtq/admin/recordings"]

# What differs between two servers by nature: a moment of the run (within a week of now: a ban's end, the next daily
# backup; the made-up server's own times are two months before), what is made at random (a token, a password, a job's or
# a token's id, a one-time link), a backup's time in its name and its size in bytes, the disk's free bytes.
NOW_WINDOW = 8 * 86400
VOLATILE = ("instance", "uptime", "health", "machine", "size", "password", "free")


def normal(value, now):
    """value with what differs by nature set aside."""
    if isinstance(value, dict):
        return {k: ("…" if k in VOLATILE else normal(v, now)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normal(v, now) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)) and now - NOW_WINDOW <= value <= now + NOW_WINDOW:
        return "NOW"
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, str):
        value = re.sub(r"odq_[0-9a-f]{12}_[A-Za-z0-9_-]{43}", "TOKEN", value)
        # A token as the pages show it (its id, then dots), and a password made at random in the message to send.
        value = re.sub(r"odq_[0-9a-f]{12}_", "odq_ID_", value)
        value = re.sub(r"(Password|비밀번호): [A-Za-z0-9]{10}\b", r"\1: PW", value)
        value = re.sub(r"\d+(\.\d+)? (GB|MB|TB|KB) free", "SIZE free", value)
        value = re.sub(r"\b[0-9a-f]{12}\b", "ID", value)
        value = re.sub(r"\d{8}-\d{6}(-\d+)?", "STAMP", value)
        value = re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?", "WHEN", value)
        value = re.sub(r"once=[A-Za-z0-9_-]+", "once=ONCE", value)
        value = re.sub(r"\b1[78]\d{8}\b", lambda m: "NOW" if abs(int(m.group(0)) - now) <= NOW_WINDOW else m.group(0), value)
    return value


def page_words(html, now):
    """A page's words, its markup and its form tokens out, times set aside: what the owner reads."""
    html = re.sub(r'name="csrf" value="[^"]*"', "", html)
    html = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\b(\d+ (s|min|h|d|mo)|just now|now)\b", "AGO", text)
    return normal(" ".join(text.split()), now)


@unittest.skipUnless(HAVE_FLASK, "needs Flask (in the tools image)")
class BackendsTest(unittest.TestCase):
    """The same script on a SQLite server and on a server of the run's network database: every answer alike."""

    @classmethod
    def setUpClass(cls):
        cls.net = backend_settings()
        if cls.net is None:
            raise unittest.SkipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        cls.schema = admin.core.schema()
        handle = dbm.connect(cls.net, "test", timed=False, schema=cls.schema)
        try:
            # The tables as the migrations leave them, once a run; emptied for each server.
            make_schema(handle, cls.schema)
        finally:
            handle.close()

    def run_script(self, network):
        """The whole script on one server: [(what was asked, its answer)]."""
        out = []
        with Install(database=not network) as inst:
            env = {"DATABASE_URL": self.net.url, "DATABASE_PASSWORD": self.net.password or ""} if network else {"DATABASE_URL": ""}
            with mock.patch.dict(os.environ, env), mock.patch.object(admin.songs, "CONTENT", inst.path("content")):
                if network:
                    handle = dbm.connect(self.net, "test", timed=False, schema=self.schema)
                    try:
                        empty_tables(handle, self.schema)
                    finally:
                        handle.close()
                # Nothing of the other server stays in this process's memory.
                admin.jobs._jobs.clear()
                admin.auth._sessions.clear()
                admin.core._kept_key = False
                self.seed(inst)
                self.script(inst, out)
        return out

    def seed(self, inst):
        """The made-up server's files and rows, through the data layer as the game would leave them."""
        os.makedirs(inst.path("content"), exist_ok=True)
        inst.write("content/songs.json", json.dumps(SONGS))
        inst.write("custom/catalog.json", json.dumps(CATALOG))
        with admin.core.db() as con:
            con.executemany("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)", MEMBERS)
            con.executemany("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", PLAYS)
            con.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", LOG)
            con.executemany("INSERT INTO PlayerDevice (puid, kind, at) VALUES (?, ?, ?)",
                            [("acc-7", "android", T0), ("acc-8", "pc", T0 + 1)])
            con.execute("INSERT INTO MemberNumber (last) VALUES (11)")
        with admin.app.test_request_context():
            _, inst.token = admin.tokens.make("tests", "write", ("admin", True, None))
        inst.sign_in()

    def ask(self, inst, method, path, out, **kw):
        """One API request with the owner's token: its answer kept in out, and given back."""
        r = inst.client.open(V1 + path, method=method, headers={"Authorization": f"Bearer {inst.token}"}, **kw)
        try:
            body = r.get_json()
        except Exception:  # noqa: BLE001 - a file, not JSON
            body = None
        answer = (r.status_code, body if body is not None else r.get_data(as_text=True))
        out.append((f"{method} {path}", answer))
        return answer[1]

    def follow(self, inst, job_id, out):
        """A job followed to its end (its answer kept)."""
        for _ in range(600):
            job = inst.client.get(V1 + f"/jobs/{job_id}", headers={"Authorization": f"Bearer {inst.token}"}).get_json()["job"]
            if job["state"] != "running":
                out.append(("job", job))
                return job
            time.sleep(0.1)
        raise AssertionError(f"job {job_id} did not end")

    def script(self, inst, out):
        """The requests, in order."""
        for path in READS:
            self.ask(inst, "GET", path, out)
        for path in PAGES:
            out.append((f"page {path}", inst.client.get(path).get_data(as_text=True)))
        # Accounts.
        self.ask(inst, "POST", "/accounts", out, json={"name": "helper", "password": "hunter22222", "admin": True})
        self.ask(inst, "POST", "/accounts", out, json={"name": "friend", "note": "a friend", "player": 8})
        for action in ("password", "disable", "enable", "make-admin", "make-player"):
            self.ask(inst, "POST", f"/accounts/friend/{action}", out)
        self.ask(inst, "POST", "/accounts/friend/link", out, json={"player": 7})
        self.ask(inst, "GET", "/accounts", out)
        # Tokens.
        made = self.ask(inst, "POST", "/tokens", out, json={"name": "script", "scope": "read"})
        self.ask(inst, "DELETE", f"/tokens/{made['token']['id']}", out)
        # The notice and maintenance.
        self.ask(inst, "PUT", "/notice", out, json={"text": "Open late tonight."})
        self.ask(inst, "GET", "/notice", out)
        self.ask(inst, "DELETE", "/notice", out)
        self.ask(inst, "PUT", "/maintenance", out, json={"message": "Back at nine."})
        self.ask(inst, "GET", "/maintenance", out)
        self.ask(inst, "DELETE", "/maintenance", out)
        # The game's settings and a player's state.
        self.ask(inst, "PUT", "/game", out, json={"unlimited": False, "start_mpoint": 1000, "start_level": 5})
        self.ask(inst, "POST", "/players/7/game/currency", out, json={"currency": "max", "how": "add", "amount": 500})
        self.ask(inst, "POST", "/players/7/game/level", out, json={"level": 10})
        self.ask(inst, "POST", "/players/7/game/items/100002", out)
        self.ask(inst, "DELETE", "/players/7/game/items/100002", out)
        self.ask(inst, "POST", "/players/7/game/unlimited", out)
        self.ask(inst, "DELETE", "/players/7/game/unlimited", out)
        self.ask(inst, "POST", "/players/8/ban", out, json={"reason": "Made-up scores", "days": 3})
        self.ask(inst, "GET", "/bans", out)
        self.ask(inst, "DELETE", "/players/8/ban", out)
        self.ask(inst, "POST", "/players/9/rename", out, json={"name": "Nine"})
        self.goals(inst, out)
        # Broadcasts and the recordings' limits.
        self.ask(inst, "PUT", "/broadcasts", out, json={"on": True, "quality": "sharp", "new_players": True})
        self.ask(inst, "POST", "/players/7/live", out)
        self.ask(inst, "DELETE", "/players/7/live", out)
        self.ask(inst, "PUT", "/recordings/limits", out, json={"cap_gb": 5, "days": 7})
        # Webhooks, and the loop's look at what happened.
        # A documentation address (TEST-NET-1): the loop only queues here, nothing is sent.
        hook = self.ask(inst, "POST", "/webhooks", out, json={"url": "https://192.0.2.10/hooks/made-up-1234", "language": "en"})
        admin.webhooks.detect()
        with admin.core.db() as con:
            con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys) "
                        "VALUES (8, 12, 990000, 'S', 999, 1, ?, 0)", (int(time.time()),))
            con.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) "
                        "VALUES (12, 8, 990000, 'S', 'Y', 'N', 999, 0)")
        admin.webhooks.detect()
        with admin.core.db() as con:
            out.append(("queued", [tuple(r) for r in con.rows("SELECT kind, event, state FROM WebhookMessage ORDER BY id")]))
        # And sent, the chat standing in: claimed, sent, settled, as the loop's sending does it.
        took = {"ok": True, "status": 204, "code": None, "retry_after": None}
        with mock.patch.object(admin.webhooks, "post", lambda url, body, timeout=None: took):
            out.append(("sent", admin.webhooks.deliver()))
        with admin.core.db() as con:
            out.append(("after sending", [tuple(r) for r in con.rows("SELECT kind, state, tries FROM WebhookMessage ORDER BY id")]))
        self.ask(inst, "PUT", f"/webhooks/{hook['webhook']['id']}", out, json={"language": "ko"})
        self.ask(inst, "GET", "/webhooks", out)
        self.ask(inst, "DELETE", f"/webhooks/{hook['webhook']['id']}", out)
        # Backups: one by hand, a player's reset and their deletion (each with its own), the first one restored.
        self.ask(inst, "PUT", "/backups/auto", out, json={"on": False})
        # A sign-in service and an account that go after the backup, and a service whose secret does not open here: the restore says
        # both.
        with admin.core.db() as con:
            put_provider(con, "gone", "Removed since", "v1:x", issuer="https://id.example.com", client_id="x")
            put_provider(con, "here", "Directory", "v1:x", position=2, urls=["ldaps://ldap.example.com"], base="dc=example")
        self.ask(inst, "POST", "/accounts", out, json={"name": "gone", "password": "hunter22"})
        first = self.ask(inst, "POST", "/backups", out)
        name = first["backup"]["name"] if "backup" in first else None
        if name is None:
            self.follow(inst, first["job"]["id"], out)
            name = sorted(n for n in os.listdir(inst.path("backups")) if n.endswith("-admin.tar.gz"))[-1]
        self.ask(inst, "POST", "/players/9/reset", out)
        self.ask(inst, "DELETE", "/players/9", out)
        for path in ("/players", "/site/rankings"):
            self.ask(inst, "GET", path, out)
        self.ask(inst, "DELETE", "/accounts/gone", out)
        with admin.core.db() as con:
            con.execute("DELETE FROM IdentityProvider WHERE id = 'gone'")
        job = self.ask(inst, "POST", f"/backups/{name}/restore", out)
        said = self.follow(inst, job["job"]["id"], out)["log"]
        self.assertRegex(" ".join(said), "1 account, the sign-in service Removed since.* password of Directory's service account again")
        # Everything again, after the restore.
        for path in READS:
            self.ask(inst, "GET", path, out)
        self.ask(inst, "POST", "/site/link", out, json={"next": "/opendmtq/player.php?id=7"})

    def goals(self, inst, out):
        """What is locked, asked for and sent, with a condition of every kind and what the players did; some of it taken off
        again, the rest left for the backup, the reset, the deletion and the restore."""
        ask = lambda method, path, **kw: self.ask(inst, method, path, out, **({"json": kw} if kw else {}))
        record = {"type": "record", "what": "grade", "value": "B", "count": 2}
        for rules, mode in (([{"type": "level", "value": 7}, {"type": "max", "value": 900}], "any"), ([record, {"type": "plays", "value": 2}], "all"),
                            ([{"type": "achievement", "value": 10}, {"type": "date", "value": T0 + 900}], "any"), ([{"type": "given"}], "any"), ([{"type": "nobody"}], "any")):
            ask("POST", "/game/locks/preview", targets=[{"kind": "song", "id": 1}], open=rules, mode=mode)
        ask("PUT", "/game/locks", targets=[{"kind": "song", "id": 1}, {"kind": "song", "id": 2}], open=[{"type": "level", "value": 7}, {"type": "q", "value": 20}])
        ask("PUT", "/game/locks", targets=[{"kind": "song", "id": 2}, {"kind": "chart", "id": 12}, {"kind": "item", "id": 100002}], open=[record], keep_played=False, **{"from": T0, "until": T0 + 10**8})
        ask("POST", "/game/locks/remove", targets=[{"kind": "chart", "id": 12}])
        ask("PUT", "/players/8/locks", targets=[{"kind": "song", "id": 1}, {"kind": "chart", "id": 21}], state="closed")
        ask("PUT", "/players/8/locks", targets=[{"kind": "song", "id": 1}], state="rule")
        ask("PUT", "/game/prices", charts=[11, 21], price=150)
        ask("PUT", "/game/prices", charts=[21], price=None)
        goal = {"what": "grade", "value": "A", "count": 2}
        quest = ask("POST", "/game/quests", place="game", goals=[goal, {"what": "play", "count": 5, "song": 1}], gifts=[{"type": "max", "value": 300}, {"type": "song", "value": 1}],
                    words={"name": {"ko": "두 가지", "en": "Two things"}})["quest"]["id"]
        more = ask("POST", "/game/quests", place="game", goals=[goal], who="some", players=[7, 9])["quest"]["id"]
        ask("PUT", "/game/quests/places/game/order", quests=[more, quest])
        ask("PUT", "/game/quests/places/weekly", each="week", day=5, hour=20)
        ask("PUT", f"/game/quests/{more}", on=False)
        ask("PUT", "/game/quests/sets/steps", on=True)
        mail = ask("POST", "/game/mails", line={"en": "Thanks"}, text={"ko": "고마워요"}, gift={"type": "q", "value": 5}, days=3)["mail"]["id"]
        ask("PUT", "/game/mails/sets/welcome", on=True)
        # As the game writes what players did of it.
        with admin.core.db() as con:
            con.execute("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (7, ?, 0, '[2,5]', ?, ?), (9, ?, 0, '[1,0]', NULL, ?)",
                        (quest, T0 + 70, T0 + 70, quest, T0 + 80))
            con.execute("INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (9, ?, ?, 'game')", (mail, T0 + 90))
            con.execute("INSERT INTO PlayerOpen (guid, kind, target, state, how, at) VALUES (7, 'song', 1, 'open', 'quest', ?)", (T0 + 70,))
        for path in (f"/game/quests/{quest}/done", f"/game/mails/{mail}/opened", "/game/locks", "/game/prices", "/game/quests", "/game/mails", *(f"/players/{p}/{of}" for p in (7, 8, 9) for of in ("locks", "quests", "mails"))):
            ask("GET", path)
        ask("DELETE", f"/game/quests/{more}")

    def test_the_same_script_answers_alike(self):
        now = time.time()
        lite = self.run_script(False)
        net = self.run_script(True)
        # The same requests in the same order (an id made at random in an address set aside).
        self.assertEqual([normal(w, now) for w, _ in lite], [normal(w, now) for w, _ in net])
        for (what, a), (_, b) in zip(lite, net):
            with self.subTest(what=what, dialect=self.net.dialect):
                if what.startswith("page "):
                    self.assertEqual(page_words(a, now), page_words(b, now))
                else:
                    self.assertEqual(normal(a, now), normal(b, now))


@unittest.skipUnless(HAVE_FLASK and shutil.which("php"), "needs Flask and PHP's command line (the tools image)")
class DataThere(unittest.TestCase):
    """ADM-485, ADM-486, ADM-487, ADM-488: a move to the run's second network database while it holds another OpenDMTQ
    server's data (two players, three plays, an account, its own database id), through the Settings card as a host install
    has it: a new server (nothing of its own: the first setup) uses that data as it is, nothing copied over it; a server
    with data of its own replaces it only when asked, and only after a backup of it on the Backups page; a database a
    running server works on is refused, whatever was asked; this server's own earlier copy there is replaced without a
    question. Before: the replace's box wiped the other server's data with no copy kept, even while it ran on it, and a
    new server had no way to use the data there."""

    def setUp(self):
        from tests import test_settings
        self.settings_tests = test_settings
        first = backend_settings()
        if first is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        # The run's second database (tests/data/run.sh makes opendmtq_b beside opendmtq, the same account's): the other
        # server's, apart from the first that BackendsTest empties.
        self.net = first.copy(name=first.name + "_b")
        self.schema = admin.core.schema()
        self.handle = dbm.connect(self.net, "test", timed=False, schema=self.schema)
        self.addCleanup(self.handle.close)
        # The other server's data, as its migrations and its players left it.
        make_schema(self.handle, self.schema)
        self.handle.executemany("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (?, ?, ?, ?, ?)",
                                [(1, "Sena", "1", "acc-1", "phone-a"), (2, "Yuna", "2", "acc-2", "phone-b")])
        self.handle.executemany("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)", [(1, 11, 900000, "S", 950, 1, T0), (1, 12, 800000, "A", 900, 1, T0 + 1),
                                                               (2, 11, 700000, "B", 850, 1, T0 + 2)])
        self.handle.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, off) VALUES ('sena', 'x', '', 0, 1, 0)")
        self.handle.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"the-other-server\"', 1)")
        # Where the other server ran: the address its last start served, its move to it, its move off port 80.
        self.handle.executemany("INSERT INTO ServerState (name, value, changed_at) VALUES (?, ?, 1)",
                                [("address", '{"host": "192.168.1.11:8791"}'),
                                 ("address_moved", '{"from": "192.168.1.9:8791", "to": "192.168.1.11:8791", "at": 1}'),
                                 ("port_moved", '{"from": 80, "to": 8791, "address": "192.168.1.11:8791", "at": 1}')])

    def fields(self, **more):
        """The Move form's fields for the run's second database."""
        kind = "pgsql" if self.net.dialect == "pgsql" else "mysql"
        return dict({"kind": kind, "host": self.net.host, "port": str(self.net.port), "name": self.net.name,
                     "user": self.net.user, "password": self.net.password or ""}, **more)

    def check(self, place, csrf):
        """The move's check step against the second database, as its sheet runs it: the checklist's region."""
        page = place.client.post("/opendmtq/admin/server/settings/db/test", follow_redirects=True,
                                 data=self.fields(csrf=csrf, which="move", step="check")).get_data(as_text=True)
        return re.search(r'<div class="check-wrap" id="db-move-check".*?</div>', page, re.S).group(0)

    def players_there(self):
        return [r[0] for r in self.handle.rows("SELECT nickname FROM Member ORDER BY id")]

    def move(self, place, csrf, **form):
        with mock.patch.object(self.settings_tests.database_card, "RESTART_AFTER", 0.01), \
                mock.patch.object(self.settings_tests.database_card, "HOLD_LIMIT", 0.5, create=True):
            r = place.client.post("/opendmtq/admin/server/settings/db/move", data=self.fields(csrf=csrf, **form))
            if r.status_code != 302 or "job=" not in r.headers.get("Location", ""):
                return None, place.client.get(r.headers.get("Location") or "/opendmtq/admin/server").get_data(as_text=True)
            job = r.headers["Location"].split("job=")[1]
            for _ in range(1200):
                if admin.jobs._jobs[job]["state"] != "running":
                    break
                time.sleep(0.05)
            time.sleep(0.7)
        return admin.jobs._jobs[job], None

    def test_a_move_leaves_no_restore_lease_behind(self):
        # ADM-573: the database a move leaves, its writes held until the restart: the move's own restore lease is given
        # back there, so that another server started on it finds no restore running (before: "busy" for up to a minute);
        # another process's stays, as does what the hold refuses. This process's lock is kept, and the lease is its again
        # once a move that stopped lets go.
        card, lock = self.settings_tests.database_card, admin.backups._restoring
        with mock.patch.object(admin.backups, "db", lambda: dbm.Pool(self.net, "admin", schema=self.schema).connection()):
            lock.acquire()
            self.addCleanup(lambda: lock._here.locked() and lock.release())
            held = "SELECT holder FROM Lease WHERE name = 'restore'"
            self.assertEqual(self.handle.value(held), admin.core.shared.HOLDER)
            let_go = card.hold_writes(self.net, 30)
            try:
                self.assertIsNone(self.handle.value(held))
                self.assertTrue(lock.locked())
                # Renewed by this process: refused while the writes are held.
                self.assertIsNone(lock._take())
                self.assertIsNone(self.handle.value(held))
            finally:
                let_go()
            self.assertTrue(lock._take())
            lock.release()
            self.assertIsNone(self.handle.value(held))
            self.handle.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('restore', 'another', ?, '')",
                                (int(time.time()) + 60,))
            card.leave_restore_lease(self.net)
            self.assertEqual(self.handle.value(held), "another")

    def test_a_new_server_uses_the_data_there(self):
        # ADM-485: the first setup's case: the check says whose data is there and what it holds; Use the data there takes
        # it as it is (nothing copied, nothing backed up, no maintenance); its page then says so.
        with self.settings_tests.Place() as place:
            csrf = place.sign_in()
            region = self.check(place, csrf)
            self.assertIn('data-has-data="1"', region)
            self.assertIn("Holds another OpenDMTQ server&#39;s data: 2 players, 3 plays", region)
            # The sheet offers the choice (a server with nothing of its own).
            self.assertIn('name="there" value="use" checked', place.page())
            job, page = self.move(place, csrf)
            self.assertIsNone(job)
            self.assertIn("Use that data, or replace it with this server's.", page)
            job, _ = self.move(place, csrf, there="use")
            self.assertEqual(job["state"], "done", job["log"])
            self.assertIn("Switching to the data there and restarting", job["log"])
            # Once (ADM-534).
            self.assertEqual(job["log"].count("Switching to the data there and restarting"), 1, job["log"])
            self.assertNotIn("Copying", "\n".join(job["log"]))
            self.assertEqual(self.players_there(), ["Sena", "Yuna"])
            self.assertEqual(json.loads(self.handle.value("SELECT value FROM ServerState WHERE name = 'db_id'")), "the-other-server")
            # Where the other server ran is gone with the use: this server's first start there notes its own address,
            # with no move from the other one's (DB-172; before, the site said for a month that this server had moved).
            self.assertEqual(self.handle.rows("SELECT name FROM ServerState WHERE name IN ('address', 'address_moved', "
                                              "'port_moved')"), [])
            self.assertEqual([n for n in os.listdir(place.path("data/backups")) if "before-replace" in n], [])
            self.assertFalse(admin.songs.maintenance()[0])
            env = place.env_file()
            self.assertTrue(env["DATABASE_URL"].endswith(f":{self.net.port}/{self.net.name}"), env)
            # On the other server's data after the restart: said once.
            with mock.patch.dict(os.environ, {"DATABASE_URL": env["DATABASE_URL"], "DATABASE_PASSWORD": self.net.password or ""}), \
                    self.settings_tests.own_handle(place):
                with mock.patch.object(admin.core, "_start_work", [self.settings_tests.database_card.after_move]):
                    admin.core.run_start_work()
                record = json.loads(self.handle.value("SELECT value FROM ServerState WHERE name = 'db_move'"))
                self.assertEqual((record["kind"], record["players"], record["plays"]), ("use", 2, 3))

    def test_a_server_with_data_replaces_it_after_a_backup(self):
        # ADM-486: the replace keeps the data there in a backup of the Backups page first; a server with data of its own
        # cannot take another server's data as it is.
        with self.settings_tests.Place() as place:
            own = dbm.Database.connect(self.settings_tests.data_settings.parse("sqlite:" + place.db), "test")
            try:
                own.execute("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (5, 'Mina', '5', 'acc-5', 'phone-c')")
                # Its own database id, as the migrations make it with every database.
                own.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('db_id', '\"this-server\"', 1)")
            finally:
                own.close()
            csrf = place.sign_in()
            self.assertNotIn('name="there"', place.page())
            job, page = self.move(place, csrf, there="use")
            self.assertIsNone(job)
            self.assertIn("only a server with no players, plays, accounts or webhooks of its own", page)
            job, page = self.move(place, csrf)
            self.assertIsNone(job)
            self.assertIn("Replace it with this server's?", page)
            self.assertEqual(self.players_there(), ["Sena", "Yuna"])
            job, _ = self.move(place, csrf, replace="yes")
            self.assertEqual(job["state"], "done", job["log"])
            self.assertIn("Backing up the data there", job["log"])
            self.assertEqual(self.players_there(), ["Mina"])
            kept = [n for n in os.listdir(place.path("data/backups")) if n.endswith("-before-replace.tar.gz")]
            self.assertEqual(len(kept), 1, os.listdir(place.path("data/backups")))
            # Named as the Backups page names it, not by its file (ADM-564).
            self.assertIn("The data that was there is kept on the Backups page, as another server's data.",
                          "\n".join(str(w) for _, w in job["said"]))
            # The backup holds the other server's players, as the Backups page restores it.
            folder = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, folder, True)
            with tarfile.open(place.path("data/backups/" + kept[0])) as tar:
                tar.extract("dmtq.db3", folder)
            con = sqlite3.connect(os.path.join(folder, "dmtq.db3"))
            try:
                self.assertEqual([r[0] for r in con.execute("SELECT nickname FROM Member ORDER BY id")], ["Sena", "Yuna"])
            finally:
                con.close()
            # ADM-496: a server that took this server's data as it is (its id) and noted its own address there: while
            # its worker holds the lease, refused as in use; stopped, its data is another server's, asked about and kept
            # in a backup before a replace, never taken for this server's own copy (DB-176; before: the id alone made it
            # this server's, and a move replaced it with no question and no backup).
            self.handle.execute("DELETE FROM Lease WHERE name = 'worker'")
            self.handle.execute("DELETE FROM ServerState WHERE name = 'address'")
            self.handle.execute("INSERT INTO ServerState (name, value, changed_at) VALUES ('address', ?, 1)",
                                ('{"host": "192.168.1.22:8791"}',))
            self.handle.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'other-pc:41:ab12cd34', ?, "
                                "'worker')", (int(time.time()) + 25,))
            region = self.check(place, csrf)
            self.assertIn("another OpenDMTQ server is using it now", region)
            job, page = self.move(place, csrf)
            self.assertIsNone(job)
            self.assertIn("another OpenDMTQ server is using it now", page)
            self.assertEqual(self.players_there(), ["Mina"])
            self.handle.execute("DELETE FROM Lease WHERE name = 'worker'")
            region = self.check(place, csrf)
            self.assertIn('data-has-data="1"', region)
            self.assertNotIn("Holds an earlier copy of this server", region)
            job, page = self.move(place, csrf)
            self.assertIsNone(job)
            self.assertIn("Replace it with this server's?", page)
            # ADM-488: this server's own copy (its id, its own address there): replaced without a question, no backup;
            # so too with the lease its own run left there, which no one renews (a move's restart, DB-177).
            self.handle.execute("UPDATE ServerState SET value = ? WHERE name = 'address'",
                                (json.dumps({"host": admin.core.PUBLIC_HOST}),))
            self.handle.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1:77:old', ?, "
                                "'worker')", (int(time.time()) + 15,))
            region = self.check(place, csrf)
            self.assertIn("Holds an earlier copy of this server&#39;s data", region)
            self.assertNotIn('data-has-data="1"', region)
            self.assertNotIn("using it now", region)
            job, page = self.move(place, csrf)
            self.assertIsNotNone(job, page)
            self.assertEqual(job["state"], "done", job["log"])
            self.assertNotIn("Backing up the data there", job["log"])
            self.assertEqual(self.players_there(), ["Mina"])

    def test_a_database_a_running_server_works_on_is_refused(self):
        # ADM-487: its worker's lease renewed a moment ago: neither replaced nor used, whatever was asked.
        self.handle.execute("INSERT INTO Lease (name, holder, until, note) VALUES ('worker', 'host-1', ?, 'worker')",
                            (int(time.time()) + 25,))
        with self.settings_tests.Place() as place:
            csrf = place.sign_in()
            region = self.check(place, csrf)
            self.assertIn("another OpenDMTQ server is using it now", region)
            for choice in ({"there": "use"}, {"replace": "yes"}):
                job, page = self.move(place, csrf, **choice)
                self.assertIsNone(job)
                self.assertIn("another OpenDMTQ server is using it now", page)
            self.assertEqual(self.players_there(), ["Sena", "Yuna"])
