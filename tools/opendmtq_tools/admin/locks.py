"""The locks on songs, charts and items, as the admin pages and the API make and take them off (PlayLock), what is settled for one
player beside them (PlayerOpen), and what a play of a chart costs (ChartPrice). The game server judges the same rows as a player's
game asks (server/game/src/locks.php): a change here holds for everybody at their game's next question."""

import json
import time

from .. import conditions
from . import game, goals
from .core import Refused, acting_who, changed, db, lang, t

KINDS = ("song", "chart", "item")
# How many earlier prices of a chart are kept for the games that still show one of them.
FORMER_PRICES = 10


def read(con):
    """Every lock: {(kind, target): {mode, rules, keep_played, from_at, until_at, changed_at, changed_by}}, in their order."""
    return {(r[0], r[1]): {"mode": r[2], "rules": goals.load(r[3], []), "keep_played": r[4], "from_at": r[5], "until_at": r[6], "changed_at": r[7], "changed_by": r[8]}
            for r in con.execute("SELECT kind, target, mode, rules, keep_played, from_at, until_at, changed_at, changed_by FROM PlayLock ORDER BY kind, target").fetchall()}


def targets_of(sent, known, must_be_there=True):
    """What a change is of, as a form or the API sends it ([{kind, id}] or ["song:187"]): [(kind, number)], each once. Refused for a
    kind there is not, none at all or too many; and, when it is to be locked, for one the server does not have."""
    out = []
    for one in sent if isinstance(sent, list) else []:
        kind, number = (one.get("kind"), one.get("id")) if isinstance(one, dict) else (str(one).split(":", 1) + [""])[:2]
        number = game.whole(number)
        if kind not in KINDS or number is None or number <= 0:
            raise Refused(400, "bad_target", t("goals.bad_target"))
        if must_be_there and known.target(kind, number) is None:
            raise Refused(404, "target_not_found", t("goals.no_target", id=f"{kind}:{number}"))
        if (kind, number) not in out:
            out.append((kind, number))
    if not out or len(out) > goals.TARGETS_MOST:
        raise Refused(400, "bad_target", t("goals.bad_targets", n=f"{goals.TARGETS_MOST:,}"))
    return out


def version_of(lock):
    """What tells a lock from what it was before a change (goals.version()); "" for none. Things locked together have the same."""
    return goals.version(lock["mode"], lock["rules"], lock["keep_played"], lock["from_at"], lock["until_at"]) if lock else ""


def unchanged(there, targets):
    """Refuses a change of locks ({(kind, target): lock} as they are now) where one of the targets ([{kind, id, if_version}]) is not what
    whoever sends it saw. One without if_version is changed whatever it is now."""
    for one in targets if isinstance(targets, list) else []:
        if isinstance(one, dict) and one.get("if_version") is not None:
            goals.meanwhile(one["if_version"], version_of(there.get((one.get("kind"), game.whole(one.get("id"))))))


def going_on(quests):
    """Those of the quests ({id: quest}) that can still be done: on, and not over."""
    now = int(time.time())
    return {number: q for number, q in quests.items() if q["on"] and (q["until_at"] is None or now < q["until_at"])}


def without_way(con, known, rows, quests):
    """Which of these locks nobody can open with these quests, {(kind, target)}: closed for good as it goes on (goals.closed()), or waiting for a
    gift that no quest and no mail gives. What is to open for nobody is in it too."""
    out = set(goals.closed(con, known, rows, quests, ever=True))
    waiting = {one for one, lock in rows.items() if lock["until_at"] is None and lock["rules"] and all(rule.get("type") == "given" for rule in lock["rules"])}
    return out | (waiting - {(gift.get("type"), gift.get("value")) for q in quests.values() for gift in q["gifts"]} - goals.given_by_mails(con)) if waiting else out


def meant(lock):
    """Whether a lock is there to open for nobody: closed by whoever made it."""
    return all(rule.get("type") == "nobody" for rule in lock["rules"])


def opens(con, known, rows, quests, mine):
    """What these quests (mine: their ids, of quests, {id: quest}) open, as a lock asks for one or as they give it: [{kind, id, name, only}].
    only: nothing else opens it, so without them nobody could."""
    now, given = int(time.time()), {(gift.get("type"), gift.get("value")) for number in mine for gift in quests[number]["gifts"]}
    found = [one for one, lock in rows.items() if (lock["until_at"] is None or now < lock["until_at"]) and known.target(*one)
             and (one in given or any(rule.get("type") == "quest" and rule.get("value") in mine for rule in lock["rules"]))]
    alone = without_way(con, known, rows, {number: q for number, q in going_on(quests).items() if number not in mine}) if found else ()
    return [{"kind": kind, "id": target, "name": known.target(kind, target), "only": (kind, target) in alone} for kind, target in found]


def view(kind, target, lock, known, opened, lost):
    """One lock as the pages and the API show it. opened: for how many players it is open; lost: whether nobody can open it any more."""
    names, now = known.names, int(time.time())
    words = conditions.rule_words((lock["rules"] or [{"type": "nobody"}])[0], None, names, now)
    return {"kind": kind, "id": target, "name": known.target(kind, target), "gone": known.target(kind, target) is None,
            # A quest its rules ask for was deleted: those who had done it have it, and nobody else by that rule.
            "quest_gone": any(rule.get("type") == "quest" and rule.get("value") not in known.quests for rule in lock["rules"]),
            "song": known.charts.get(target, (None,))[0] if kind == "chart" else target if kind == "song" else None,
            "mode": lock["mode"], "rules": lock["rules"], "keep_played": bool(lock["keep_played"]), "from": lock["from_at"], "until": lock["until_at"],
            # Whether it is there now, by its own time.
            "on": (lock["from_at"] is None or now >= lock["from_at"]) and (lock["until_at"] is None or now < lock["until_at"]),
            "short": {lang: conditions.plain_short(text) for lang, text in words["short"].items()}, "line": conditions.lock_sentence(lock, names, now),
            "says": conditions.lock_sentence(lock, names, now, "say"), "open": opened, "closed_for_good": lost, "version": version_of(lock),
            "changed": lock["changed_at"], "by": lock["changed_by"]}


def listed():
    """Every lock there is, with its words and for how many players it is open: {items, players, counts: {song, chart, item}, version: of them
    all}."""
    with db() as con:
        known, rows = goals.Known(con), read(con)
        everyone = goals.Everyone(con, known)
        opened = everyone.open_for([(lock, kind, target) for (kind, target), lock in rows.items()]) if rows else []
        lost = without_way(con, known, rows, going_on(known.quests)) if rows else ()
    items = [view(kind, target, lock, known, n, (kind, target) in lost and not meant(lock)) for ((kind, target), lock), n in zip(rows.items(), opened)]
    return {"items": items, "players": len(everyone.players), "counts": {kind: sum(i["kind"] == kind for i in items) for kind in KINDS}, "version": version_of_all(rows)}


def version_of_all(rows):
    """The version of everything that is locked ({(kind, target): lock})."""
    return goals.version([[*one, version_of(lock)] for one, lock in rows.items()])


def checked(con, sent, wanted, known):
    """A lock as it is sent, in its one shape, for these things (targets_of()): a rule one of them cannot have is refused, and so is one that
    asks for a play of what it closes, or with which something could never be opened any more. A rule all of them have already stays as it
    is, whatever became of the quest or the song it names. Its times as goals.moment() takes them."""
    sent = sent if isinstance(sent, dict) else {}
    # A day a song opens from may come as the page's field has it.
    rules = [dict(r, value=goals.moment(r.get("value"))) if isinstance(r, dict) and r.get("type") == "date" else r for r in sent.get("rules") or []]
    lock = {**sent, "rules": rules, "from_at": goals.moment(sent.get("from")), "until_at": goals.moment(sent.get("until"))}
    there = read(con)
    first, *others = [there[one]["rules"] if one in there else [] for one in wanted]
    kept = [rule for rule in first if all(rule in rules for rules in others)]
    for kind in sorted({kind for kind, _ in wanted}):
        out = goals.clean(conditions.clean_lock, lock, kind, known.rules(), kept)
    goals.not_over(out["until_at"])
    own = conditions.own_condition([rule for rule in out["rules"] if rule not in kept], wanted, known.playable["charts"])
    if own:
        raise Refused(400, "bad_own_condition", t("goals.bad_own_condition", name=known.target(*own[:2])[lang()], n=f"{own[2]:,}"))
    closing = closes_for_good(con, known, there, dict.fromkeys(wanted, out))
    if closing:
        names = ", ".join(known.target(*one)[lang()] for one in closing[:3])
        raise Refused(400, "bad_own_condition", t("goals.bad_closed_for_good", names=t("goals.names_more", names=names, n=f"{len(closing) - 3:,}") if len(closing) > 3 else names))
    return out


def closes_for_good(con, known, there, new):
    """What nobody could ever open any more by playing once these new locks ({(kind, target): lock}) are kept beside those there are, and
    still could before: [(kind, target)], what they are on first. What is to open for nobody is meant so, and not in it; what it was the only
    way to is."""
    after = {one for one, lock in goals.closed(con, known, {**there, **new}, known.quests, ever=True).items() if not meant(lock) and known.target(*one)}
    if not after:
        return []
    before = {one for one, lock in goals.closed(con, known, there, known.quests, ever=True).items() if not meant(lock)}
    return sorted(after - before, key=lambda one: (one not in new, KINDS.index(one[0]), one[1]))


def preview(sent, targets, wait=True):
    """What a lock would say and for how many players it would be open (all of the targets), with nothing kept: {line, says, short, open,
    players, closed_for_good, lock: its one shape}. One that cannot be kept is refused as save() refuses it. wait False: open may be None, for
    a page that asks for it once more (goals.Everyone.open_to())."""
    with db() as con:
        known = goals.Known(con)
        wanted = targets_of(targets, known)
        lock = checked(con, sent, wanted, known)
        everyone = goals.Everyone(con, known)
        opened = everyone.open_for_all([(lock, kind, target) for kind, target in wanted], wait)
        lost = not meant(lock) and bool(without_way(con, known, {**read(con), **dict.fromkeys(wanted, lock)}, going_on(known.quests)) & set(wanted))
    now = int(time.time())
    words = conditions.rule_words(lock["rules"][0], None, known.names, now)
    return {"line": conditions.lock_sentence(lock, known.names, now), "says": conditions.lock_sentence(lock, known.names, now, "say"), "short": {lang: conditions.plain_short(s) for lang, s in words["short"].items()},
            "open": opened, "players": len(everyone.players), "closed_for_good": lost,
            "lock": {"mode": lock["mode"], "rules": lock["rules"], "keep_played": bool(lock["keep_played"]), "from": lock["from_at"], "until": lock["until_at"]}}


def said(targets, known):
    """Which things a change was of, for its line in the log: up to three by name, and how many more."""
    names = [(known.target(*one) or {"en": f"{one[0]} {one[1]}"})["en"] for one in targets[:3]]
    return ", ".join(names) + (f" +{len(targets) - 3}" if len(targets) > 3 else "")


def save(targets, sent):
    """Locks these things, or changes what opens them: the same for each, in one transaction. A target may say which version of its lock was seen
    (unchanged()). Returns how many."""
    with db() as con:
        known = goals.Known(con)
        wanted = targets_of(targets, known)
        who, now = acting_who() or "", int(time.time())

        def work(tx):
            unchanged(read(tx), targets)
            # Against the locks as they are now: two changes at once could close in two halves what neither closes alone.
            lock = checked(tx, sent, wanted, known)
            for kind, target in wanted:
                tx.execute("""INSERT INTO PlayLock (kind, target, mode, rules, keep_played, from_at, until_at, changed_at, changed_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                              ON CONFLICT (kind, target) DO UPDATE SET mode = excluded.mode, rules = excluded.rules, keep_played = excluded.keep_played,
                              from_at = excluded.from_at, until_at = excluded.until_at, changed_at = excluded.changed_at, changed_by = excluded.changed_by""",
                           (kind, target, lock["mode"], json.dumps(lock["rules"], ensure_ascii=False), lock["keep_played"], lock["from_at"], lock["until_at"], now, who))
            return lock

        lock = con.write("locks", work)
    opens = (" and " if lock["mode"] == "all" else " or ").join(conditions.rule_words(rule, None, known.names, now)["line"]["en"] for rule in lock["rules"])
    changed("locks:save", f"{said(wanted, known)}: {opens}")
    return len(wanted)


def remove(targets=None, if_version=None):
    """Takes the locks off these things, each of which may say the version seen (unchanged()), or off everything (targets None; if_version: the
    version of them all that was seen). Returns how many were there."""
    with db() as con:
        known = goals.Known()
        wanted = None if targets is None else targets_of(targets, known, must_be_there=False)

        def work(tx):
            there = read(tx)
            unchanged(there, targets)
            if wanted is None:
                goals.meanwhile(if_version, version_of_all(there))
            gone = list(there) if wanted is None else [one for one in wanted if one in there]
            if wanted is None:
                tx.execute("DELETE FROM PlayLock")
            for kind, target in gone if wanted is not None else []:
                tx.execute("DELETE FROM PlayLock WHERE kind = ? AND target = ?", (kind, target))
            return gone

        gone = con.write("locks", work)
    if gone:
        changed("locks:remove-all" if wanted is None else "locks:remove", said(gone, known))
    return len(gone)


# ------------------------------------------------------------------------------------------------------- one player

def player_locks(pid):
    """What is locked, as it stands for one player: [{kind, id, name, state, how, says, left}], state open or closed; how: why it is open
    (rule, paid, quest, mail, hand, bought, given) or None; left: the rules that do not hold, with how far they are, in words.
    What is settled for them by hand without any lock on it is in it too."""
    with db() as con:
        who = game.player_or_refuse(con, pid, None)
        known, rows = goals.Known(con), read(con)
        facts = goals.Everyone(con, known, only=pid).facts.get(pid)
        settled = facts.get("open") if facts else {}
        by_hand = {(name.split(":")[0], int(name.split(":")[1])) for name, (state, _) in settled.items() if state == "closed"}
        out = []
        for kind, target in [*rows, *sorted(by_hand - set(rows))]:
            lock = rows.get((kind, target), {"mode": "any", "rules": [{"type": "nobody"}], "keep_played": 0, "from_at": None, "until_at": None})
            judged = conditions.judge(lock, kind, target, facts, known.charts)
            named = settled.get(f"{kind}:{target}")
            words = conditions.lock_words(judged, known.names, facts.get("now")) if judged else None
            out.append({"kind": kind, "id": target, "name": known.target(kind, target), "state": "closed" if judged else "open",
                        "how": named[1] if named else None if judged else "rule", "hand": bool(named and named[1] == "hand"), "locked": (kind, target) in rows,
                        "says": words["long"] if words else None,
                        "left": [{"says": conditions.rule_words(rule, have, known.names, facts.get("now"))["line"], "have": have, "need": need}
                                 for rule, have, need in (judged["left"] if judged else [])]})
    return {"who": who, "items": out}


def settle(pid, targets, state, seen=None):
    """Settles for one player by hand that these things are open or closed for them, or leaves them to their locks again (state open,
    closed, rule). What a payment, a quest or a mail opened goes behind it and counts again when it is taken back. Returns {who, n}."""
    if state not in ("open", "closed", "rule"):
        raise Refused(400, "bad_state", t("goals.bad_state"))
    with db() as con:
        known = goals.Known()
        wanted = targets_of(targets, known, must_be_there=state != "rule")

        def work(tx):
            who = game.player_or_refuse(tx, pid, seen)
            for kind, target in wanted:
                if state == "rule":
                    tx.execute("UPDATE PlayerOpen SET hand = '' WHERE guid = ? AND kind = ? AND target = ?", (pid, kind, target))
                    # Nothing paid, given or told beside it.
                    tx.execute("DELETE FROM PlayerOpen WHERE guid = ? AND kind = ? AND target = ? AND state = ''", (pid, kind, target))
                else:
                    tx.execute("""INSERT INTO PlayerOpen (guid, kind, target, state, how, hand, at) VALUES (?, ?, ?, '', '', ?, ?)
                                  ON CONFLICT (guid, kind, target) DO UPDATE SET hand = excluded.hand""",
                               (pid, kind, target, state, int(time.time())))
            return who

        who = con.write(f"player:{pid}", work)
    changed(f"player_locks:{state}", f"{who}: {said(wanted, known)}", player=pid)
    return {"who": who, "n": len(wanted)}


# ------------------------------------------------------------------------------------------------------- a chart's price

def prices():
    """What a play of each chart costs: [{chart, song, name, price, currency, own}], the client's own table's with what is set here
    (own) in its place, by song and chart."""
    known = goals.Known()
    out = {int(c["pattern_id"]): {"price": int(c["point_value"]), "currency": "max" if int(c["point_type"]) == 1 else "q", "own": False} for c in game.catalog()["point_charts"]}
    with db() as con:
        # One without a point has the client's own price again.
        for chart, point in con.execute("SELECT pattern_id, point FROM ChartPrice WHERE point IS NOT NULL").fetchall():
            out[chart] = {"price": point, "currency": "max", "own": True}
    return [{"chart": chart, "song": known.charts[chart][0], "name": known.target("chart", chart), **price}
            for chart, price in sorted(out.items(), key=lambda one: (known.charts.get(one[0], (0,))[0], one[0])) if chart in known.charts]


def set_price(charts, price):
    """Sets what a play of these charts costs in MAX POINT (0: nothing), or leaves it to the client's own table again (None). Returns how many."""
    known = goals.Known()
    if not isinstance(charts, list) or not 1 <= len(charts) <= goals.TARGETS_MOST:
        raise Refused(400, "bad_target", t("goals.bad_charts", n=f"{goals.TARGETS_MOST:,}"))
    wanted = targets_of([{"kind": "chart", "id": c} for c in charts], known, must_be_there=price is not None)
    n = None if price is None else game.whole(price)
    if price is not None and (n is None or not 0 <= n <= game.POINTS_MAX):
        raise Refused(400, "bad_amount", t("game.bad_amount"))
    who, now = acting_who() or "", int(time.time())

    def work(tx):
        have = {chart: was for chart, *was in tx.execute("SELECT pattern_id, point, changed_at, former FROM ChartPrice").fetchall()}
        # Higher than any before it: the game server compares it with the last change a player's game was told of.
        at = max([now, *(was[1] + 1 for was in have.values())])
        for _, chart in wanted:
            point, since, former = have.get(chart, (None, None, None))
            # As it is already: no change, which would only push an older price out.
            if point == n:
                continue
            # What it was goes with it, as a game that is on still shows that. Only so many: what is older is not known any more.
            was = [] if since is None else [[since, point], *json.loads(former or "[]")]
            if len(was) > FORMER_PRICES:
                was[FORMER_PRICES - 1:] = [[0, -1]]
            tx.execute("""INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by, former) VALUES (?, ?, ?, ?, ?)
                          ON CONFLICT (pattern_id) DO UPDATE SET point = excluded.point, changed_at = excluded.changed_at, changed_by = excluded.changed_by, former = excluded.former""",
                       (chart, n, at, who, json.dumps(was, separators=(",", ":"))))

    with db() as con:
        con.write("locks", work)
    changed("locks:price" if n is not None else "locks:price-own", said(wanted, known) + (f": {n:,} MAX POINT" if n is not None else ""))
    return len(wanted)
