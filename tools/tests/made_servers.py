"""Made-up servers of songs, locks, quests and mails, and a player who begins anew on each and does everything that is open to them: what
they never open is closed for good. By the judge's own words (conditions.judge()), one lock and one play at a time, where the rules work
the same out at once (quest_rules.closed_for_good() and the game server's odq_closed_for_good()).

Run as a program it writes such servers as tests/game/quests.json has its cases, for the game server's own rules (tests/game/quests.php):
python3 tools/tests/made_servers.py <how many> <seed>, with tools/ on PYTHONPATH."""

import json
import random
import sys

from opendmtq_tools import conditions, quest_rules

NOW = 1796300000


def made(dice, songs, locked):
    """A server of so many songs with about so many locks, as quests.json's cases have one. Dense with rings: songs that ask for each other, by
    a play, by a quest that asks for them, by a gift of one."""
    charts, number = {}, 100
    for song in range(1, songs + 1):
        for _ in range(dice.randint(1, 5 if songs < 20 else 9)):
            number += 1
            charts[number] = [song, dice.choice([3, 4, 5]), dice.randint(0, 3), dice.randint(1, 10)]
    hidden = [song for song in range(1, songs + 1) if dice.random() < 0.06]

    def asked(whats):
        """A play of a song, of a kind of chart, or of several songs."""
        out = {"what": dice.choice(whats)}
        if out["what"] == "grade":
            out["value"] = "A"
        if dice.random() < 0.6:
            out["song"] = dice.randint(1, songs + (dice.random() < 0.1))
        if dice.random() < 0.3:
            out["line"] = dice.choice([3, 4, 5])
        if dice.random() < 0.3:
            out["signature"] = dice.randint(0, 3)
        if "song" not in out and dice.random() < 0.2:
            out["stars"] = dice.randint(2, 10)
        if "song" not in out and dice.random() < 0.6:
            out["count"] = dice.randint(2, max(2, songs - 1))
        return out

    many = dice.randint(0, 8)

    def rule(kind):
        what = dice.choices(["record", "plays", "quest", "level", "given", "nobody", "date", "achievement", "max"], [40, 8, 18, 5, 8, 4, 1, 1, 2])[0]
        if what == "record":
            return {"type": what, **asked(["clear", "grade", "all_combo"])}
        if what == "plays":
            return {"type": what, "value": 5, **({"song": dice.randint(1, songs)} if dice.random() < 0.7 else {})}
        if what == "quest":
            return {"type": what, "value": dice.randint(1, many + 1)}
        if what == "max" and kind != "song":
            what = "given"
        return {"type": what, **({"value": {"level": 20, "date": NOW + 9000, "achievement": 13, "max": 500}[what]} if what not in ("given", "nobody") else {})}
    locks = {}
    for _ in range(locked):
        kind = dice.choices(["song", "chart", "item"], [80, 15, 5])[0]
        target = {"song": dice.randint(1, songs), "chart": dice.choice(list(charts)), "item": dice.randint(1, 3)}[kind]
        locks[kind, target] = {"kind": kind, "target": target, "mode": dice.choice(["any", "any", "all"]), "rules": [],
                               "from_at": dice.choice([None] * 9 + [NOW + 500]), "until_at": dice.choice([None] * 9 + [NOW - 500])}
        for one in [rule(kind) for _ in range(dice.choice([1, 1, 1, 2, 3]))]:
            # The same rule twice is one, as a lock is kept.
            locks[kind, target]["rules"] += [] if one in locks[kind, target]["rules"] else [one]
    quests = []
    for number in range(1, many + 1):
        goals = []
        for _ in range(dice.choice([1, 1, 2])):
            goal = asked(["clear", "play", "combo"])
            goals.append({**goal, **({"value": 50} if goal["what"] == "combo" else {}), **({"different": 1} if "song" not in goal and goal.get("count") and dice.random() < 0.6 else {})})
        gifts = [{"type": kind, "value": target} for kind, target in dice.sample(sorted(locks), min(len(locks), dice.choice([0, 0, 1, 2])))]
        quests.append({"id": number, "on": dice.random() < 0.85, "goals": goals, "gifts": gifts or [{"type": "max", "value": 5}]})
    given = [f"{kind}:{target}" for kind, target in dice.sample(sorted(locks), min(len(locks), dice.choice([0, 0, 0, 1])))]
    return {"charts": charts, "hidden": hidden, "locks": list(locks.values()), "quests": quests, "given": given, "now": NOW, "level": dice.choice([1, 1, 99])}


def played(server):
    """What a player who begins anew there never opens, as ["song:1", ...]: they clear every chart that is open to them with a perfect play, as often
    as they like, do the quests that this does, buy what is for sale, wait for the days to come, and look again."""
    charts = {number: tuple(chart) for number, chart in server["charts"].items()}
    locks = {f"{lock['kind']}:{lock['target']}": lock for lock in server["locks"]}
    gives = {f"{gift['type']}:{gift['value']}" for quest in server["quests"] for gift in quest["gifts"]}
    # What the owner gives by name, where no quest does.
    settled = {name: ("open", "mail") for name in server["given"]}
    settled.update({name: ("open", "hand") for name, lock in locks.items()
                    if name not in gives and any(rule["type"] == "given" for rule in lock["rules"]) and (lock["mode"] == "any" or {r["type"] for r in lock["rules"]} == {"given"})})
    done, closed = set(), set(locks)
    while True:
        on = {n: chart for n, chart in charts.items() if chart[0] not in server["hidden"] and f"song:{chart[0]}" not in closed and f"chart:{n}" not in closed}
        plays = {n: [n, "S", 2000000, 1000, True, True, 9999] for n in on}
        for quest in server["quests"]:
            for goal in quest["goals"]:
                fits = {on[n][0] for n in on if conditions.play_meets(goal, plays[n], on[n])}
                if len(fits) < (goal.get("count", 1) if goal.get("different") else 1):
                    break
            else:
                done.add(quest["id"])
                settled.update({f"{gift['type']}:{gift['value']}": ("open", "quest") for gift in quest["gifts"]})
        facts = conditions.Facts({"now": server["now"], "player": {"level": 99 if on else server["level"], "mpoint": 10**9, "qpoint": 10**9, "unlimited": False},
                                  "records": [play[:6] for play in plays.values()], "plays": dict.fromkeys(on, 10**6), "achievements": set(range(1, 36)), "quests": done, "open": settled})
        still = set()
        for name, lock in locks.items():
            kind, target = name.split(":")
            # A day comes by itself; "given" beside other rules is given by the owner as well, where no quest gives the thing.
            waits = {**lock, "rules": [{"type": "level", "value": 0} if rule["type"] == "date" or rule["type"] == "given" and name not in gives else rule for rule in lock["rules"]]}
            judged = conditions.judge(waits, kind, int(target), facts, charts)
            if judged is not None and judged["price"] is None:
                still.add(name)
        if still == closed:
            return sorted(closed)
        closed = still


def rules_say(server):
    """The same by the rules: (what is closed for good, the quests that can be done beside it)."""
    charts, quests = {number: tuple(chart) for number, chart in server["charts"].items()}, {quest["id"]: quest for quest in server["quests"]}
    fits = quest_rules.chart_fits(charts, set(server["hidden"]))
    given = {(kind, int(number)) for kind, number in (name.split(":") for name in server["given"])}
    closed = quest_rules.closed_for_good({(lock["kind"], lock["target"]): lock for lock in server["locks"]}, quests, charts, fits, given, server["now"], server["level"])
    shut = quest_rules.shut_songs(closed, charts)
    return sorted(f"{kind}:{number}" for kind, number in closed), [number for number, quest in quests.items() if quest["on"] and quest_rules.sound(quest, charts, fits, shut)]


def servers(many, seed):
    """So many of them, every tenth with the songs of a usual one."""
    dice = random.Random(seed)
    for n in range(many):
        size = dice.randint(60, 200) if n % 10 == 9 else dice.randint(2, 9)
        yield made(dice, size, dice.randint(1, size + 3) if size < 20 else dice.randint(40, 150))


def main():
    out = []
    for server in servers(int(sys.argv[1]), int(sys.argv[2])):
        closed, can = rules_say(server)
        out.append({**server, "closed": played(server), "can": can})
        if closed != out[-1]["closed"]:
            sys.exit(f"server {len(out)}: the rules say {closed}, the player {out[-1]['closed']}")
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
