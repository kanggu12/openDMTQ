"""The admin service with sign-in services made up for it, for looks at their pages in a browser (tests/signin/look.js): the
real pages and everything behind them on a temporary install with a few accounts, with the services of one moment in its
database and nobody at the other end of them. The moment is a path of its own:

    /stand/<name>     the services of that moment kept in place of the ones there (moment()), then on to the Sign-in page
    /stand-land/<state>    the page between a service and this server, in that state (landing())
    /stand-said/<name>     the admin pages' sign-in page with what a sign-in that did not go through says
    /opendmtq/sso/check    what a directory says of an ID, for the site beside it (tests/signin/stand.php)

What is asked of a service is answered as a real one would for what was typed (tried(), find()): an address or a client with
"down", "tls", "wrong" or "elsewhere" in it stops where its name says. The site's stylesheet, faces and icon come from server/portal.

    python3 tests/signin/stand.py [port]      (in the tools image, with the repository's tools/ and server/ beside it)
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
PORTAL = os.path.join(ROOT, "server", "portal")

from flask import flash, jsonify, redirect, render_template, request, send_file  # noqa: E402
from tests import test_admin  # noqa: E402
from opendmtq_tools import admin  # noqa: E402
from opendmtq_tools.admin import core, signin_page, signin_work  # noqa: E402
from opendmtq_tools.signin import events, ldap, presets, providers, secrets, trial  # noqa: E402
from opendmtq_tools.signin.errors import BadFields, SignInError  # noqa: E402
from opendmtq_tools.signin.mapping import Person  # noqa: E402

MINUTE, HOUR, DAY = 60, 3600, 86400


def ago(seconds):
    """A moment that long ago."""
    return int(time.time()) - seconds


def came(*rows):
    """A service's last sign-ins: (how long ago, who, door, outcome, why, what is known of why) each."""
    return [(ago(r[0]), r[1], r[2], r[3], r[4], events.kept(r[5] if len(r) > 5 else {})) for r in rows]


def authority():
    """A certificate authority's own certificate, made for this run."""
    folder = tempfile.mkdtemp()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", folder + "/key.pem", "-out", folder + "/ca.pem",
                    "-days", "1825", "-subj", "/CN=Corp Root CA"], check=True, capture_output=True)
    with open(folder + "/ca.pem", encoding="ascii") as f:
        return f.read()


CA = authority()


def provider(key, kind, name, doors, settings, admins="", groups=(), domain="", **more):
    """A service's row: the preset's own settings with these over them."""
    rules = [{"group": admins, "role": "admin"}] if admins else []
    rules += [{"group": g, "role": "player"} for g in groups] + ([{"claim": "hd", "has": domain, "role": "player"}] if domain else [])
    preset = more.pop("preset", key)
    base = {"id": key, "callback": key if kind == "oidc" else "", "kind": kind, "name": name, "off": 0, "doors": doors, "make_accounts": 1, "made_at": ago(30 * DAY), "changed_at": ago(30 * DAY),
            "settings": {**presets.of_kind(kind), **presets.preset(preset)["fills"], "preset": preset, **settings},
            "rules": {"rules": rules, "default": "refuse" if groups or domain else "player"},
            "ok_at": None, "fail_at": None, "fail_why": None, "fail_values": None, "secret": "s3cret", "events": []}
    return dict(base, **more)


def services():
    """Every service the moments are made of, by a short name."""
    everywhere, players = ["admin", "site", "launcher"], ["site", "launcher"]
    made = [
        provider("keycloak", "oidc", "Keycloak", everywhere, {"issuer": "https://auth.example.com/realms/studio", "client_id": "opendmtq"},
                 admins="dmtq-admins", ok_at=ago(12 * MINUTE),
                 events=came((12 * MINUTE, "minseo", "site", "ok", ""), (3 * HOUR, "haneul.k", "launcher", "ok", ""),
                             (5 * HOUR, "j.park", "admin", "not_allowed", "not_admin"), (DAY, "yuna", "site", "refused", "cancelled"),
                             (2 * DAY, "minseo", "launcher", "ok", ""))),
        provider("ad", "ldap", "Active Directory", players, {"urls": ["ldaps://dc1.corp.example:636"], "bind_dn": "dmtq@corp.example", "base": "", "ca": CA},
                 groups=("CN=dmtq-players,OU=Groups,DC=corp,DC=example", "CN=Studio,OU=Groups,DC=corp,DC=example"), ok_at=ago(40 * MINUTE),
                 events=came((40 * MINUTE, "dohyun.lee", "site", "ok", ""), (2 * HOUR, "seoyeon", "site", "wrong", "password_wrong"),
                             (2 * HOUR, "seoyeon", "site", "ok", ""), (DAY, "t.cho", "launcher", "off", "person_locked"))),
        provider("google", "oidc", "Google", ["site"], {"issuer": "https://accounts.google.com", "client_id": "401822-dmtq.apps.googleusercontent.com"},
                 make_accounts=0),
        provider("entra", "oidc", "Microsoft Entra ID", everywhere,
                 {"issuer": "https://login.microsoftonline.com/8f0c2a41-5b7e-4d39-9a16-2c53d7e0b4f8/v2.0", "client_id": "b3a5e1d0-77c2-4f5b-8e94-61f0d2c8a735"},
                 ok_at=ago(2 * DAY), events=came((2 * DAY, "jiho@corp.example", "admin", "ok", ""))),
        provider("okta", "oidc", "Okta", players, {"issuer": "https://studio.okta.com", "client_id": "0oa8f2k1xwPdmtq"},
                 ok_at=ago(9 * DAY), events=came((9 * DAY, "sua", "site", "ok", ""))),
        provider("authentik", "oidc", "Authentik", players, {"issuer": "https://id.example.net/application/o/opendmtq/", "client_id": "a7Dq0mVfR2"},
                 ok_at=ago(6 * HOUR), events=came((6 * HOUR, "rin", "site", "ok", ""))),
        provider("adfs", "oidc", "AD FS", everywhere, {"issuer": "https://adfs.corp.example/adfs", "client_id": "dmtq-site"},
                 ok_at=ago(DAY), events=came((DAY, "CORP\\hjeong", "site", "ok", ""))),
        provider("school", "oidc", "학교 계정" if core.lang() == "ko" else "School account", ["site", "launcher"], {"issuer": "https://sso.school.example", "client_id": "dmtq"},
                 preset="oidc", ok_at=ago(5 * DAY), events=came((5 * DAY, "20311", "site", "ok", ""))),
    ]
    return {p["id"]: p for p in made}


def moment(name):
    """The services of a moment, in their order."""
    s = services()
    if name in ("none", "lan"):
        out = []
    elif name == "three":
        out = [s["keycloak"], s["ad"], s["google"]]
    elif name == "trouble":
        # Each state that stops a service: no answer, a secret of another server's, another address, switched off.
        late = {"address": "dc1.corp.example:636", "seconds": 5}
        there = dict(s["keycloak"]["settings"], return_url="https://old.example.com/opendmtq/sso/callback/keycloak")
        out = [dict(s["ad"], fail_at=ago(25 * MINUTE), fail_why="timeout", fail_values=events.kept(late),
                    events=came((25 * MINUTE, "dohyun.lee", "site", "down", "timeout", late)) + s["ad"]["events"][:3]),
               dict(s["entra"], secret=None), dict(s["keycloak"], settings=there), dict(s["okta"], off=1)]
    elif name == "password":
        out = [dict(s["ad"], secret=None)]
    elif name == "unfinished":
        out = [s["ad"], dict(s["keycloak"], off=providers.NEVER_ON, ok_at=None, events=[])]
    elif name in ("seven", "eight"):
        out = [s[k] for k in ("keycloak", "entra", "google", "authentik", "okta", "adfs", "school") + (("ad",) if name == "eight" else ())]
        # Every one of them at the site, for its sign-in page with seven.
        out = [dict(r, doors=["admin", "site", "launcher"]) for r in out]
    elif name == "ldap":
        out = [dict(s["ad"], doors=["admin", "site", "launcher"])]
    elif name == "trio":
        out = [s["keycloak"], s["entra"], s["adfs"], dict(s["ad"], doors=["admin", "site", "launcher"])]
    else:
        out = [s["keycloak"]]
    return out


def keep(made):
    """These services in the database in place of the ones there, with their last sign-ins and the accounts linked to them."""
    with core.db() as con:
        for table in ("IdentityProvider", "SignInEvent", "IdentityLink"):
            con.execute(f"DELETE FROM {table}")
        for at, row in enumerate(made):
            name = "client_secret" if row["kind"] == "oidc" else "bind_password"
            # One without a secret here is one whose secret another server encrypted.
            places = providers.good_for(row["kind"], row["settings"], name)
            sealed = secrets.seal(con, row["id"], name, row["secret"], places) if row["secret"] else secrets.seal(con, "elsewhere", name, "x")
            kept = {"position": at, "secrets": json.dumps({name: sealed}), **{k: v if not isinstance(v, (dict, list)) else json.dumps(v)
                                                                             for k, v in row.items() if k not in ("secret", "events")}}
            con.execute(f"INSERT INTO IdentityProvider ({', '.join(kept)}) VALUES ({', '.join('?' * len(kept))})", tuple(kept.values()))
            for when, who, door, outcome, why, values in reversed(row["events"]):
                con.execute("INSERT INTO SignInEvent (at, provider, door, who, account, outcome, why, why_values, address) VALUES (?, ?, ?, ?, '', ?, ?, ?, '')",
                            (when, row["id"], door, who, outcome, why, values))
            for account, mine in LINKS.items():
                for provider_id, who in mine:
                    if provider_id == row["id"]:
                        con.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at, last_at) VALUES (?, ?, ?, ?, ?, ?)",
                                    (provider_id, "id-" + who, account, who, ago(20 * DAY), ago(DAY)))


# The server's own address now, and whether the game server behind it answers.
now = {"host": "play.example.com:8791", "https": True, "ok": True, "said": ""}


def site_url():
    """The public address of the moment."""
    return ("https://" if now["https"] else "http://") + now["host"]


def back():
    """The return address at it."""
    return site_url() + "/opendmtq/sso/callback/keycloak"


# The directory's people, by their ID there.
PEOPLE = {"dohyun.lee": ("도현", "Dohyun"), "yuna.s": ("유나", "Yuna"), "taemin.k": ("태민", "Taemin")}


def find(db, provider, login, until=None):
    """A person looked up in a directory: one of PEOPLE (yuna.s is an account's already), or nobody."""
    time.sleep(0.2)
    if login not in PEOPLE:
        raise SignInError("nobody", login=login)
    if login == "yuna.s":
        db.execute("DELETE FROM IdentityLink WHERE subject = 'id-yuna.s'")
        db.execute("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES (?, 'id-yuna.s', 'yuna', 'yuna.s', ?)", (provider.id, ago(DAY)))
    return Person("id-" + login, login, PEOPLE[login][0 if core.lang() == "ko" else 1], "", ["dmtq-players", "Studio", "VPN"])


def group_places(db, kind, fields, old=None):
    """The places of a directory's groups as a save looks for them: Studio is two of them, the others one each."""
    rules = providers.whole_fields(kind, fields, old)["rules"].get("rules") or []
    names = {n: rule["group"] for n, rule in enumerate(rules) if kind == "ldap" and "=" not in rule.get("group", "=")}
    two = {f"rules.rules.{n}.group": [f"CN={name},OU={unit},DC=corp,DC=example" for unit in ("Groups", "Guests,OU=Building 2")]
           for n, name in names.items() if name.casefold() == "studio"}
    if two:
        raise BadFields(dict.fromkeys(two, "group_twice"), two)
    return {name: f"CN={name},OU=Groups,DC=corp,DC=example" for name in names.values()}


def tried(db, kind, fields, old=None, return_url="", login="", password=""):
    """The test of a service (trial.run()) as a service there would let it end: stopped where a name in it says, else passed."""
    bad = {k: v for k, v in providers.check_fields(kind, fields, old).items() if k.startswith(("settings", "secrets", "rules"))}
    if bad:
        raise BadFields(bad)
    time.sleep(0.2)
    whole = providers.whole_fields(kind, fields, old)
    s, typed = whole["settings"], "".join(fields.get("secrets", {}).values())
    ours = s["issuer"] if kind == "oidc" else s["urls"][0]
    host = ours.partition("://")[2].partition("/")[0]
    passed = {"reach": {"fact": "ms", "ms": 14}}
    if "down" in host:
        return trial.answer(kind, {}, SignInError("no_answer", address=host if ":" in host else host + ":443"))
    if "tls" in host and not s["ca"]:
        return trial.answer(kind, passed, SignInError("tls_authority"))
    passed["tls"] = {"fact": "tls", "version": "TLS 1.3", "subject": host.partition(":")[0]}
    if kind == "oidc":
        passed.update(document={"fact": "issuer", "issuer": s["issuer"]}, keys={"fact": "keys", "n": 2})
        if "wrong" in typed:
            return trial.answer(kind, passed, SignInError("client_wrong", client=s["client_id"]))
        passed["client"] = {"fact": "client", "client": s["client_id"]}
        if "elsewhere" in host:
            return trial.answer(kind, passed, SignInError("return_refused", return_url=return_url))
        passed["return"] = {"fact": "return", "return_url": return_url}
        return trial.answer(kind, passed)
    if "wrong" in typed:
        return trial.answer(kind, passed, SignInError("bind_wrong", account=s["bind_dn"]))
    passed.update(bind={"fact": "bind", "account": s["bind_dn"]}, base={"fact": "people_more", "people": "dohyun.lee, seoyeon, t.cho"})
    if not login:
        return trial.answer(kind, passed)
    # One person looked up: found with their groups, switched off there, or nobody.
    if login == "t.cho":
        return trial.answer(kind, passed, SignInError("person_off", login=login))
    if login not in PEOPLE:
        return trial.answer(kind, passed, SignInError("nobody", login=login))
    one = {"login": login, "name": PEOPLE[login][0 if core.lang() == "ko" else 1], "groups": ["dmtq-players", "Studio", "VPN"]}
    return trial.answer(kind, {**passed, "person": {"fact": "found", "who": login}, "rights": {"fact": "player"}}, None, {"person": one})


def said_of(login):
    """What a directory says of an ID typed at the site, whatever the password is."""
    why = {"seoyeon": "rules_refuse", "dohyun.lee": "person_locked", "t.cho": "person_stopped", "jiho": "timeout", "haneul.kim": "no_account"}.get(login, "password_wrong")
    outcome = {"timeout": "down", "password_wrong": "wrong", "person_stopped": "wrong", "person_locked": "off"}.get(why, "not_allowed")
    # Never counted as a guess: every one of them comes from the run's one address.
    return {"outcome": outcome, "why": why, "account": "", "provider": "ad", "name": "Active Directory", "counts": False}


# Who the accounts are at the services.
LINKS = {"minseo": [("keycloak", "minseo")], "haneul.k": [("keycloak", "haneul.k")],
         "dohyun.lee": [("ad", "dohyun.lee"), ("keycloak", "dohyun.lee@example.com")]}


def landing(state):
    """The page between a service and this server, in each of its states."""
    ko = core.lang() == "ko"
    service = {"name": "Keycloak", "mark": "K"}
    tried = {"ok": True, "why": "", "values": {}, "who": "minseo", "email": "minseo@example.com", "groups": ["dmtq-players", "Studio"],
             "role": "player", "account": "minseo", "new": True}
    # What a page goes on with from a one-time address: the service again, for somebody else.
    going = {"to": "/opendmtq/sso/open", "form": {"going": "token", "fit": "fit", "other": "1"}}
    values = {
        "hand": dict(service, to="/opendmtq/login.php", form={"once": "once", "next": "/opendmtq/"}),
        "open": dict(to="/opendmtq/sso/open"),
        "refused-rules": dict(service, outcome="not_allowed", why="rules_refuse", who="j.park", to="/opendmtq/login.php", other="/opendmtq/sso/start?other=1"),
        "refused-account": dict(name="Google", mark="G", outcome="not_allowed", why="no_account", who="haneul.kim@example.com", to="/opendmtq/login.php", other="/opendmtq/sso/start?other=1"),
        "refused-late": dict(outcome="refused", why="ran_out", to="/opendmtq/login.php"),
        "refused-owner": dict(service, outcome="refused", why="token_signature", to="/opendmtq/login.php"),
        "refused-taken": dict(service, linking=True, outcome="not_allowed", why="person_linked", who="j.park", account="jiho", **going),
        "refused-nobody": dict(service, linking=True, outcome="not_allowed", why="rules_refuse", who="j.park", **going),
        "refused-waited": dict(linking=True, outcome="refused", why="ran_out"),
        "tried": dict(service, result=tried, other="/opendmtq/sso/open", asks=going["form"]),
        "tried-nowhere": dict(service, result=dict(tried, ok=False, why="rules_refuse", values={"login": "j.park"}, who="j.park", email="j.park@example.com",
                                                   groups=["Design", "Everyone"], role="refuse", account="", new=False),
                              other="/opendmtq/sso/open", asks=going["form"]),
        "tried-return": dict(service, result={"ok": False, "why": "return_refused", "values": {"return_url": back()}}),
        "link": dict(service, account="minseo", to="/opendmtq/sso/open", form={"key": "key", "go": "1"}),
        "ask": dict(service, who="seoyeon@example.com", account="seoyeon", to="/opendmtq/sso/open", form={"going": "token", "fit": "fit"}, other="/opendmtq/sso/open", asks=going["form"]),
        "linked": dict(service, who="minseo", account="minseo", to="/opendmtq/sso/start"),
        "gone": {},
    }[state]
    return signin_page.lands(state.split("-")[0], **values)


def stand(app):
    """The fixture's own answers, before the service's."""
    @app.before_request
    def made_up():
        path = request.path
        # The site's files, as the server answers them beside these pages.
        if path.startswith("/opendmtq/") and not path.startswith(("/opendmtq/admin", "/opendmtq/sso", "/opendmtq/api")):
            file = os.path.normpath(os.path.join(PORTAL, path[len("/opendmtq/"):]))
            if file.startswith(PORTAL) and os.path.isfile(file) and not file.endswith(".php"):
                return send_file(file, max_age=3600)
            return ("", 404)
        if path.startswith("/stand/"):
            name = path[len("/stand/"):]
            # A server at home: no domain, plain HTTP, which Google and Microsoft do not register.
            now["host"], now["https"] = ("192.168.0.10:8791", False) if name == "lan" else ("play.example.com:8791", True)
            # The game server does not answer: its light stands in the bar, beside every page's name.
            now["ok"] = name != "dark"
            keep(moment(name))
            return redirect("/opendmtq/admin/signin")
        if path.startswith("/stand-land/"):
            page = render_template("signin_land.html", lands=landing(path[len("/stand-land/"):]))
            # The page that goes on by itself is looked at: without its script's line.
            return re.sub(r"<script>\(function \(f\).*?</script>", "", page)
        if path.startswith("/stand-said/"):
            now["said"] = path[len("/stand-said/"):]
            return redirect("/opendmtq/admin/login")
        if path == "/opendmtq/admin/login" and now["said"]:
            # On the sign-in page itself, which has its words in its form: as the form answers (the right password of an account
            # whose admin rights a service's group gave), or as a service sent somebody back.
            why, now["said"] = now["said"], ""
            outcome, name, who, beside = {
                "rights_by_service": ("not_allowed", "Keycloak", "minseo", {"now": "Keycloak"}), "timeout": ("down", "Active Directory", "j.park", {}),
            }.get(why, ("not_allowed", "Keycloak", "j.park", {"other": "Keycloak"}))
            flash(signin_page.said(outcome, why, name, who), "bad")
            return render_template("login.html", disabled=False, name=who if "now" in beside else "", ways=signin_page.ways("admin", **beside))
        if path == "/opendmtq/sso/check":
            return jsonify(said_of((request.get_json(silent=True) or {}).get("login", "")))
        return None


def accounts(path):
    """A few accounts, as a server a while in use has them."""
    con = sqlite3.connect(path)
    people = [("minseo", "2층", 0, 12 * MINUTE, 40), ("haneul.k", "운영 담당", 1, 3 * HOUR, 38), ("dohyun.lee", "", 0, 40 * MINUTE, 21),
              ("seoyeon", "", 0, 2 * HOUR, 21), ("yuna", "옆자리 유나", 0, DAY, 12), ("jiho", "", 1, 2 * DAY, 9), ("taemin", "", 0, None, 2)]
    # Whose admin rights a service's group gave, and for how many days yet; whose were over before they came back.
    given = {"haneul.k": ("keycloak", 1, 27), "dohyun.lee": ("ad", 1, -4)}
    for name, note, rights, last, days in people:
        con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, signed_in_at, off, guid) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (name, "external:none", note, rights, ago(days * DAY), ago(last) if last else None, 1 if name == "taemin" else 0))
        if name in given:
            service, rights, left = given[name]
            con.execute("UPDATE SiteUser SET admin = ?, admin_by = ?, admin_until = ? WHERE name = ?", (rights, service, ago(-left * DAY), name))
    con.commit()
    con.close()


if __name__ == "__main__":
    with test_admin.Install() as install:
        accounts(install.db)
        # Nobody at the other end: what is asked of a service is answered here.
        trial.run, ldap.find, providers._group_places = tried, find, group_places
        signin_work.this_pc.site_url = site_url
        # The server as it runs, at its address: healthy, but where the moment says otherwise.
        core.server_health = lambda fresh=False: {"ok": True, "https": now["https"], "patch": "0.13.0"} if now["ok"] else None
        stand(admin.app)
        # First of all the service's own checks, so that the stand's paths need no sign-in.
        order = admin.app.before_request_funcs[None]
        order.insert(0, order.pop())
        admin.app.run(host="0.0.0.0", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000, threaded=True)
