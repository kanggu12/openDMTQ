"""The admin service over a made-up server, for the tests of the Game page, the Songs page and a player's page in a browser
(tests/goals/pages.sh): the real pages and everything behind them on a temporary install with 24 songs, 16 players and their plays, and
the moments of stand.py. The site's files and the songs' pictures, which the server answers beside these pages, come from here too.

    python3 tests/goals/made.py [port]      (in the tools image, with the repository's tools/ and server/ beside it)
"""

import io
import json
import os
import sqlite3
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
PORTAL = os.path.join(ROOT, "server", "portal")

from flask import request, send_file  # noqa: E402
from tests import test_admin  # noqa: E402
from opendmtq_tools import admin  # noqa: E402
from opendmtq_tools.admin import core, game, songs  # noqa: E402

DAY = 86400
TITLES = ["First Light", "Paper Planes", "Neon Rain", "Glass Garden", "Midnight Relay", "Static Bloom", "Harbor Lights", "Second Wind", "Velvet Engine", "Violet Hour", "Long Way Home",
          "Tin Soldier", "새벽의 정원", "별이 지는 곳", "바람의 노래", "Red Line", "Blue Hour", "Gold Rush", "Silver Thread", "Grace Note", "Wild Card", "Slow Burn",
          # As long as a title gets, in both languages.
          "The Very Long and Winding Title of a Song That Somebody Made for a Winter Night", "어느 겨울밤 별이 쏟아지던 바닷가에서 들려온 아주 긴 제목의 노래"]
PLAYERS = ["Sena", "Haneul", "유나", "민호", "NightOwl", "서준", "kairu", "TempoZero", "Arin", "별빛", "jiho", "Mochi", "Daeun", "RINGO", "도윤", "Leo"]
LEVELS = [62, 48, 37, 55, 12, 23, 8, 71, 19, 44, 15, 3, 27, 1, 33, 20]
GEAR = {"C": {30001: ("Aiden", "에이든"), 30006: ("Bolt", "볼트"), 30007: ("Sora", "소라")}, "F": {40001: ("Life Guard", "라이프 가드")}, "N": {90001: ("Prism Note", "프리즘 노트")},
        "K": {100001: ("Carbon", "카본"), 100005: ("Aurora", "오로라")}}


def charts(song):
    """A song's charts: NORMAL, HARD and EXPERT of three lines, and an EASY one of the first three songs."""
    out = [{"pattern_id": (song - 1) * 9 + 3 * (line - 3) + sign, "line": line, "signature": sign, "difficulty": 1 + (song + 3 * sign) % 10} for line in (3, 4, 5) for sign in (1, 2, 3)]
    return out + [{"pattern_id": 1000 + song, "line": 3, "signature": 0, "difficulty": 1}] * (song <= 3)


def made(install):
    """The songs, the catalog, the players and their plays."""
    os.makedirs(install.path("content"))
    listed = [{"song_id": n, "name": f"made{n}", "full_name": title, "artist_name": f"Artist {n % 7 + 1}", "genre": ("Pop", "Rock", "House", "Trance")[n % 4], "hidden_yn": "N",
               "song_patterns": charts(n)} for n, title in enumerate(TITLES, 1)]
    install.write("content/songs.json", json.dumps(listed, ensure_ascii=False))
    os.makedirs(install.path("custom/thumbs"), exist_ok=True)
    for song in listed:
        with open(install.path(f"custom/thumbs/{song['name']}.jpg"), "wb") as f:
            f.write(jacket(song["name"]))
    install.write("custom/catalog.json", json.dumps({
        "items": [30001, 40001, 100001], "unlock_product": None, "products": {}, "point_charts": [{"pattern_id": 3, "point_type": 1, "point_value": 300}],
        "gear": {kind: [[n, names[0]] for n, names in items.items()] for kind, items in GEAR.items()},
        "names": {code: {str(n): names[i] for items in GEAR.values() for n, names in items.items()} for i, code in enumerate(("en", "ko"))},
        "achievements": {"en": {"13": "100 songs cleared"}, "ko": {"13": "100곡 클리어"}}}, ensure_ascii=False))
    now = int(time.time())
    with sqlite3.connect(install.db) as con:
        for n, (name, level) in enumerate(zip(PLAYERS, LEVELS), 1):
            con.execute("INSERT INTO Member (id, nickname, guid, udid, puid) VALUES (?, ?, ?, ?, ?)", (n, name, str(n), f"made-{n}", f"player-{n}"))
            con.execute("INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (?, ?, ?, ?, 0, 1)", (n, 1000 * n, 10 * n, game.level_exp(level)))
            for song in range(1, len(TITLES) + 1):
                if (song * n) % 5 < 3:
                    chart, score, grade = charts(song)[song % 3]["pattern_id"], 500000 + 1000 * ((song * 37 + n * 91) % 480), "SAAB"[(song + n) % 4]
                    con.execute("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, plays) VALUES (?, ?, ?, ?, 'N', 'N', 950, 1)", (chart, n, score, grade))
                    con.execute("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (?, ?, ?, ?, 950, 1, ?)",
                                (n, chart, score, grade, now - (song * n % 29) * DAY - 3600))


def jacket(name):
    """A song's picture, made up from its name: a sky of its own colours with a ring in it."""
    from PIL import Image, ImageDraw
    n = sum(map(ord, name))
    top, low = [(n * 53 % 90, n * 31 % 70, 60 + n * 17 % 90), (90 + n * 29 % 150, 60 + n * 41 % 130, 90 + n * 23 % 140)]
    im = Image.new("RGB", (256, 144))
    draw = ImageDraw.Draw(im)
    for y in range(144):
        draw.line((0, y, 256, y), fill=tuple(a + (b - a) * y // 144 for a, b in zip(top, low)))
    draw.ellipse((60 + n % 70, 30, 130 + n % 70, 100), outline=(240, 240, 230), width=3)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def beside(app):
    """What the server answers beside the admin pages."""
    @app.before_request
    def site_files():
        path = request.path
        if path.startswith("/opendmtq/") and not path.startswith(("/opendmtq/admin", "/opendmtq/api")):
            file = os.path.normpath(os.path.join(PORTAL, path[len("/opendmtq/"):]))
            return send_file(file, max_age=3600) if file.startswith(PORTAL) and os.path.isfile(file) and not file.endswith(".php") else ("", 404)
        return None
    # Before the service's own checks: these need no sign-in.
    order = app.before_request_funcs[None]
    order.insert(0, order.pop())


if __name__ == "__main__":
    with test_admin.Install() as install:
        made(install)
        songs.CONTENT = install.path("content")
        # The game's data is there as well: its own file, which nothing here reads.
        patch = songs.patch_dir(songs.content_web())
        os.makedirs(patch, exist_ok=True)
        open(os.path.join(patch, "patch_new.csv.lz4"), "wb").close()
        # The server as it runs, with the moments and the name of stand.py.
        core.server_health = lambda fresh=False: {"ok": True, "https": False, "patch": "0.14.0"}
        import stand
        stand.put(stand.nothing())
        beside(admin.app)
        admin.app.run(host="0.0.0.0", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000, threaded=True)
