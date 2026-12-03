"""Phones signing in and saving at once, against the game server as the game speaks to it: PHONES phones start together,
every fifth with the device id of the one before
(two phones of one player); each signs in as the game does (the platform's login with its device id, then the game's own
login with the token it gave), asks for its lists and opens its mails, then plays PLAYS songs: a chart's start
(game.getPreviewPlayInfo, which hands the play its token) and the play's save (game.savePlayResult with that token, and in the
same request what the game asks again after a play), each signed with its own sign-in's key. A 503 of the platform's login is
tried again a second later, as the SDK does; a save answered SVC.05099 is sent again, as the game's own retry popup does. Prints
one JSON line: each phone's device id, player, saves and what each earned, the quests told done and the songs at its end, the tries
made again and any error, and the time of every login, list and save (tests/game/crowd_check.php checks it against the database).

Usage: python3 tests/game/crowd.py http://127.0.0.1:18701 [PHONES=50] [PLAYS=6]
"""

import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
PHONES = int(sys.argv[2]) if len(sys.argv) > 2 else 50
PLAYS = int(sys.argv[3]) if len(sys.argv) > 3 else 6
# A phone's game, as the platform's login reads its agent (an Android phone: its kind is noted for the Accounts page).
AGENT = "Dalvik/2.1.0 (Linux; U; Android 13; SM-A000N Build/TP1A.220624.014)"
# A play of 100 notes, every one judged 100 %: place 12 of the client's counts (65,000 with its bonuses).
STAT = [0] * 12 + [100]


def post(path, body, headers):
    """One request: (status, body), whatever the status; (0, b"") when nothing came back."""
    req = urllib.request.Request(BASE + path, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError:
        return 0, b""


def batch(key, calls):
    """Calls of the game's RPC in one request, signed with `key` as the game signs (MD5 of the key and the body), from an app that shows
    the server's locks, quests and mails (app=1): each one's (result, error)."""
    body = json.dumps([{"id": i, "method": method, "params": params} for i, (method, params) in enumerate(calls, 1)]).encode()
    status, data = post("/DMQ/rpc?app=1", body, {"Content-Type": "application/json", "User-Agent": AGENT,
                                                 "Fp": hashlib.md5(key.encode() + body).hexdigest()})
    try:
        return [(reply.get("result"), reply.get("error")) for reply in json.loads(data)]
    except (ValueError, AttributeError, TypeError):
        return [(None, {"code": f"HTTP {status}"})] * len(calls)


def call(key, method, params):
    """One call alone."""
    return batch(key, [(method, params)])[0]


def look(guid):
    """What the game asks again after its sign-in and after a play."""
    return [("game.getUserAsset", [guid]), ("game.getOwnQuestList", [guid]), ("game.getOwnSongList", [guid]), ("game.getDefaultSetting", []),
            ("game.getPatternUsePointData", [])]


def phone(i, udid, start, out):
    """One phone from its start to its last save, its figures into out[i]."""
    mine = {"udid": udid, "guid": None, "saves": [], "again": 0, "errors": [], "login_s": None, "list_s": None, "save_s": [], "songs": [], "quests": 0}
    out[i] = mine
    start.wait()
    t0 = time.monotonic()
    # The platform's login, tried again a second after a 503 (the SDK's Retry-After), ten times at most.
    token = ""
    for _ in range(10):
        status, data = post("/api/accounts/v3/global/login_dmq", f"app_id=576&udid={udid}&device_cd=ANDROID".encode(),
                            {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": AGENT})
        if status == 200:
            token = json.loads(data)["value"]["access_token"]
            break
        mine["again"] += 1
        time.sleep(1)
    if not token:
        mine["errors"].append("platform login")
        return
    # The game's own login, signed with the empty key the game has before it.
    result, error = call("", "user.loginV2", [token, " ", "", "1.3.4", "ANDROID", "KR"])
    if error is not None or not isinstance(result, dict):
        mine["errors"].append(f"game login: {error}")
        return
    mine["login_s"] = time.monotonic() - t0
    guid, key = int(result["guid"]), result["SECRET_KEY"]
    mine["guid"] = guid
    # The lists of the start, and the mail there is, opened: two phones of one player open it at once.
    t1 = time.monotonic()
    lists = batch(key, [*look(guid), ("game.getOwnPatternScore", [guid]), ("shop.getOwnItemList", [guid]), ("game.getOwnAchievementList", [guid]), ("memo.getMemoList", [guid, 0, 50])])
    mine["list_s"] = time.monotonic() - t1
    mine["errors"] += [f"list: {error}" for _, error in lists if error is not None]
    for mail in lists[-1][0] or []:
        call(key, "shop.receiveItem", [guid, mail["memo_id"]])
    for k in range(PLAYS):
        # A chart of the stand-in songs (nine a song: make_content.php), another for each phone and play: 100 to 199, songs
        # 12 to 23, where protocol.sh's catalog has no chart that costs MAX POINT (a start then takes nothing).
        chart = 100 + (i * 7 + k * 13) % 100
        t1 = time.monotonic()
        started, error = call(key, "game.getPreviewPlayInfo", [guid, chart])
        if error is not None:
            mine["errors"].append(f"start: {error}")
            continue
        params = [guid, chart, STAT, 100, 0, [0, 0, 0], [0, 0, 0], started["game_token"]]
        # The game's retry popup sends the same result again after SVC.05099, as often as the player asks.
        for _ in range(10):
            replies = batch(key, [("game.savePlayResult", params), *look(guid)])
            saved, error = replies[0]
            if not (error or {}).get("code") == "SVC.05099":
                break
            mine["again"] += 1
        if error is not None:
            mine["errors"].append(f"save: {error}")
            continue
        mine["saves"].append({"chart": chart, "mpoint": saved["mpoint"], "exp": saved["exp"]})
        # The quests it finished, and the songs the player has after it.
        mine["quests"] += sum(1 for quest in ((saved.get("own_quests") or {}).get("complete") or {}).values() if quest)
        mine["songs"] = (replies[3][0] or {}).get("song_ids") or []
        mine["save_s"].append(time.monotonic() - t1)


def main():
    # Every fifth phone shares the device id of the one before it: two phones of one player.
    udids = []
    for i in range(PHONES):
        udids.append(udids[i - 1] if i % 5 == 4 else f"crowd-phone-{i:03d}")
    out = [None] * PHONES
    start = threading.Barrier(PHONES + 1)
    threads = [threading.Thread(target=phone, args=(i, udids[i], start, out)) for i in range(PHONES)]
    for t in threads:
        t.start()
    t0 = time.monotonic()
    start.wait()
    for t in threads:
        t.join()
    wall = time.monotonic() - t0
    print(json.dumps({"phones": out, "plays": PLAYS, "wall_s": wall}))


if __name__ == "__main__":
    main()
