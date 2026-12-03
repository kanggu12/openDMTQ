"""The admin service with sign-in services made up for it, for looks at their pages in a browser (tests/signin/look.js): the
real pages, their templates, words, stylesheet and scripts, on a temporary install with a few accounts, and the services of
one moment in place of the sign-in module's. The moment is a path of its own:

    /stand/<name>     every page from now on as at that moment (moment()), then on to the Sign-in page
    /stand-land/<state>    the page between a service and this server, in that state (landing())
    /stand-said/<name>     the admin pages' sign-in page with what a sign-in that did not go through says

A step's check is answered as the real one would be for what was typed: an address or a client with "down", "tls" or "wrong"
in it stops where its name says. Nothing it is sent is kept. The site's stylesheet, faces and icon come from server/portal.

    python3 tests/signin/stand.py [port]      (in the tools image, with the repository's tools/ and server/ beside it)
"""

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

from flask import flash, redirect, render_template, request, send_file, url_for  # noqa: E402
from tests import test_admin  # noqa: E402
from opendmtq_tools import admin  # noqa: E402
from opendmtq_tools.admin import accounts as accounts_page, core, lifecycle, signin_page  # noqa: E402
from opendmtq_tools.admin.core import t  # noqa: E402

MINUTE, HOUR, DAY = 60, 3600, 86400
BACK = "https://play.example.com:8791/opendmtq/sso/callback"


def ago(seconds):
    """A moment that long ago."""
    return int(time.time()) - seconds


def came(*rows):
    """A service's last sign-ins: (how long ago, who, door, outcome, why, what is known of why) each."""
    return [{"at": ago(r[0]), "who": r[1], "door": r[2], "outcome": r[3], "why": r[4], "values": r[5] if len(r) > 5 else {}} for r in rows]


def authority():
    """A certificate authority's own certificate, made for this run."""
    folder = tempfile.mkdtemp()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", folder + "/key.pem", "-out", folder + "/ca.pem",
                    "-days", "1825", "-subj", "/CN=Corp Root CA"], check=True, capture_output=True)
    with open(folder + "/ca.pem", encoding="ascii") as f:
        return f.read()


CA = authority()


def provider(key, kind, name, doors, settings, answers=None, admins="", groups=(), domain="", **more):
    """A service as the sign-in module gives it to a page."""
    rules = [{"group": admins, "role": "admin"}] if admins else []
    rules += [{"group": g, "role": "player"} for g in groups] + ([{"claim": "hd", "has": domain, "role": "player"}] if domain else [])
    preset = more.pop("preset", key)
    base = {"id": key, "kind": kind, "preset": preset, "name": name, "on": True, "doors": doors, "settings": dict(settings, preset=preset),
            "answers": answers or {}, "make_accounts": True, "rules": {"rules": rules, "default": "refuse" if groups or domain else "player"},
            "ok_at": None, "fail_at": None, "fail_why": "", "problem": "", "events": []}
    return dict(base, **more)


def services():
    """Every service the moments are made of, by a short name."""
    everywhere, players = ["admin", "site", "launcher"], ["site", "launcher"]
    made = [
        provider("keycloak", "oidc", "Keycloak", everywhere, {"issuer": "https://auth.example.com/realms/studio", "client_id": "opendmtq"},
                 {"address": "https://auth.example.com", "realm": "studio"}, admins="dmtq-admins", ok_at=ago(12 * MINUTE),
                 events=came((12 * MINUTE, "minseo", "site", "ok", ""), (3 * HOUR, "haneul.k", "launcher", "ok", ""),
                             (5 * HOUR, "j.park", "admin", "not_allowed", "not_admin"), (DAY, "yuna", "site", "refused", "cancelled"),
                             (2 * DAY, "minseo", "launcher", "ok", ""))),
        provider("ad", "ldap", "Active Directory", players, {"urls": ["ldaps://dc1.corp.example:636"], "bind_dn": "dmtq@corp.example", "base": "", "ca": CA},
                 groups=("dmtq-players", "Studio"), ok_at=ago(40 * MINUTE),
                 events=came((40 * MINUTE, "dohyun.lee", "site", "ok", ""), (2 * HOUR, "seoyeon", "site", "wrong", "password_wrong"),
                             (2 * HOUR, "seoyeon", "site", "ok", ""), (DAY, "t.cho", "launcher", "off", "person_locked"))),
        provider("google", "oidc", "Google", ["site"], {"issuer": "https://accounts.google.com", "client_id": "401822-dmtq.apps.googleusercontent.com"},
                 make_accounts=False),
        provider("entra", "oidc", "Microsoft Entra ID", everywhere,
                 {"issuer": "https://login.microsoftonline.com/8f0c2a41-5b7e-4d39-9a16-2c53d7e0b4f8/v2.0", "client_id": "b3a5e1d0-77c2-4f5b-8e94-61f0d2c8a735"},
                 {"tenant": "8f0c2a41-5b7e-4d39-9a16-2c53d7e0b4f8"}, ok_at=ago(2 * DAY), events=came((2 * DAY, "jiho@corp.example", "admin", "ok", ""))),
        provider("okta", "oidc", "Okta", players, {"issuer": "https://studio.okta.com", "client_id": "0oa8f2k1xwPdmtq"},
                 {"address": "https://studio.okta.com"}, ok_at=ago(9 * DAY), events=came((9 * DAY, "sua", "site", "ok", ""))),
        provider("authentik", "oidc", "Authentik", players, {"issuer": "https://id.example.net/application/o/opendmtq/", "client_id": "a7Dq0mVfR2"},
                 {"address": "https://id.example.net", "application": "opendmtq"}, ok_at=ago(6 * HOUR), events=came((6 * HOUR, "rin", "site", "ok", ""))),
        provider("adfs", "oidc", "AD FS", everywhere, {"issuer": "https://adfs.corp.example/adfs", "client_id": "dmtq-site"},
                 {"address": "https://adfs.corp.example"}, ok_at=ago(DAY), events=came((DAY, "CORP\\hjeong", "site", "ok", ""))),
        provider("school", "oidc", "학교 계정" if core.lang() == "ko" else "School account", ["site", "launcher"], {"issuer": "https://sso.school.example", "client_id": "dmtq"},
                 {"issuer": "https://sso.school.example"}, preset="oidc", ok_at=ago(5 * DAY), events=came((5 * DAY, "20311", "site", "ok", ""))),
    ]
    return {p["id"]: p for p in made}


def moment(name):
    """The services of a moment, in their order."""
    s = services()
    if name == "none":
        out = []
    elif name == "three":
        out = [s["keycloak"], s["ad"], s["google"]]
    elif name == "trouble":
        # Each state that stops a service: no answer, a secret of another server's, another address, switched off.
        late = {"address": "dc1.corp.example:636", "seconds": 5}
        out = [dict(s["ad"], fail_at=ago(25 * MINUTE), fail_why="timeout", fail_values=late,
                    events=came((25 * MINUTE, "dohyun.lee", "site", "down", "timeout", late)) + s["ad"]["events"][:3]),
               dict(s["entra"], problem="secret_unreadable"), dict(s["keycloak"], moved=True), dict(s["okta"], on=False)]
    elif name == "password":
        out = [dict(s["ad"], problem="secret_unreadable")]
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
    return [dict(r, returns={"now": back(), "moved": r.pop("moved", False)}) for r in out]


# The moment the pages are at, and the server's own address then.
now = {"name": "one", "host": "play.example.com:8791", "https": True}


def back():
    """The return address at the moment's public address."""
    return ("https://" if now["https"] else "http://") + now["host"] + "/opendmtq/sso/callback"


def check(form):
    """A step's check as the sign-in module answers it for what was typed: stopped where a name in it says, else passed."""
    preset = signin_page.BY_KEY.get(form.get("preset", ""), {})
    kind = preset.get("kind", "oidc")
    ldap = kind == "ldap"
    service = form.get("service")
    prefix = f"w-{service}" if service else "add"
    typed = " ".join(form.get(k, "") for k in form if k.startswith(preset.get("key", "") + "_")) + form.get("host", "")
    host = form.get("host") or "auth.example.com"
    issuer = "https://auth.example.com/realms/studio"
    # An authority's certificate given, as a path or a file.
    sent = request.files.get("ca_file")
    given = bool(form.get("ca_path") or (sent and sent.filename))
    facts = {"reach": {"fact": "ms", "ms": 14}, "tls": {"fact": "tls", "version": "TLS 1.3", "subject": "dc1.corp.example" if ldap else "auth.example.com"}}
    if ldap:
        facts.update(bind={"fact": "bind", "account": form.get("bind_dn", "")}, base={"fact": "people_more", "people": "dohyun.lee, seoyeon, t.cho"})
    else:
        facts.update(document={"fact": "issuer", "issuer": issuer}, keys={"fact": "keys", "n": 2}, client={"fact": "client", "client": form.get("client_id", "")})
        facts["return"] = {"fact": "return", "return_url": back()}
    bad = None
    if "down" in typed:
        bad = ("reach", "no_answer", {"address": f"{host}:{form.get('port', 443)}"})
    elif "tls" in typed and not given:
        bad = ("tls", "tls_authority", {})
    elif "wrong" in form.get("client_secret", "") + form.get("bind_password", ""):
        bad = ("bind", "bind_wrong", {"account": form.get("bind_dn", "")}) if ldap else ("client", "client_wrong", {"client": form.get("client_id", "")})
    found, login = {}, form.get("try_login", "").strip()
    if ldap and login and not bad:
        # One person looked up: found with their groups, or nobody.
        if login == "yerin":
            bad = ("person", "nobody", {"login": login})
        else:
            found = {"person": {"login": login, "name": "도현" if core.lang() == "ko" else "Dohyun", "groups": ["dmtq-players", "Studio", "VPN"]}}
            facts.update(person={"fact": "found", "who": login}, rights={"fact": "player"})
    steps = []
    for keys in signin_page.CHECK_LINES[kind]:
        for key in keys:
            stopped = any(s["state"] == "bad" for s in steps)
            if bad and key == bad[0]:
                steps.append({"key": key, "state": "bad", "why": bad[1], "values": bad[2]})
            else:
                steps.append({"key": key, "state": "ok" if key in facts and not stopped else "skip", "why": "", "values": facts.get(key, {})})
    lifecycle.keep_check(f"{prefix}-check-ldap" if ldap else f"{prefix}-check", bad is None, signin_page.check_lines(kind, {"steps": steps, "found": found}))


def person(form):
    """A person looked up in a directory to link an account to: found, found and linked to another, or nobody."""
    login = form.get("login", "").strip()
    name = {"yuna.s": ("유나", "Yuna")}.get(login, ("도현", "Dohyun"))[0 if core.lang() == "ko" else 1]
    found = None if login == "yerin" else {"login": login, "name": name, "groups": []}
    lines = signin_page.person_line(login, found, "nobody", "yuna" if login == "yuna.s" else "")
    lifecycle.keep_check("link-check", found is not None, lines)


# Who the accounts are at the services.
LINKS = {"minseo": [{"provider": "keycloak", "name": "minseo"}], "haneul.k": [{"provider": "keycloak", "name": "haneul.k"}],
         "dohyun.lee": [{"provider": "ad", "name": "dohyun.lee"}, {"provider": "keycloak", "name": "dohyun.lee@example.com"}]}


def landing(state):
    """The page between a service and this server, in each of its states."""
    ko = core.lang() == "ko"
    service = {"name": "Keycloak", "mark": "K"}
    tried = {"ok": True, "why": "", "values": {}, "who": "minseo", "email": "minseo@example.com", "groups": ["dmtq-players", "Studio"],
             "role": "player", "account": "minseo", "new": True}
    values = {
        "hand": dict(service, to="/opendmtq/login.php", form={"once": "once", "next": "/opendmtq/"}),
        "open": dict(to="/opendmtq/sso/open"),
        "refused-rules": dict(service, outcome="not_allowed", why="rules_refuse", who="j.park", to="/opendmtq/login.php"),
        "refused-account": dict(name="Google", mark="G", outcome="not_allowed", why="no_account", who="haneul.kim@example.com", to="/opendmtq/login.php"),
        "refused-late": dict(outcome="refused", why="ran_out", to="/opendmtq/login.php"),
        "refused-owner": dict(service, outcome="refused", why="token_signature", to="/opendmtq/login.php"),
        "tried": dict(service, result=tried),
        "tried-nowhere": dict(service, result=dict(tried, ok=False, why="rules_refuse", values={"login": "j.park"}, who="j.park", email="j.park@example.com",
                                                   groups=["Design", "Everyone"], role="refuse", account="", new=False)),
        "tried-return": dict(service, result={"ok": False, "why": "return_refused", "values": {"return_url": back()}}),
        "link": dict(service, account="minseo", to="/opendmtq/sso/open", form={"key": "key", "go": "1"}),
        "linked": dict(service, account="minseo"),
        "gone": {},
    }[state]
    return signin_page.landing(state.split("-")[0], **values)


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
            now["name"] = name
            # A server at home: no domain, plain HTTP, which Google and Microsoft do not register.
            now["host"], now["https"] = ("192.168.0.10:8791", False) if name == "lan" else ("play.example.com:8791", True)
            return redirect("/opendmtq/admin/signin")
        if path.startswith("/stand-land/"):
            page = render_template("signin_land.html", land=landing(path[len("/stand-land/"):]))
            # The page that goes on by itself is looked at: without its script's line.
            return re.sub(r"<script>\(function \(f\).*?</script>", "", page)
        if path.startswith("/stand-said/"):
            why = path[len("/stand-said/"):]
            outcome = {"rules_refuse": "not_allowed", "not_admin": "not_allowed", "timeout": "down"}[why]
            flash(signin_page.said(outcome, why, "Active Directory" if why == "timeout" else "Keycloak", "j.park"), "bad")
            return redirect("/opendmtq/admin/login")
        if path == "/opendmtq/admin/accounts" and request.method == "POST":
            if request.form.get("step") == "check":
                time.sleep(0.2)
                person(request.form)
            elif request.form.get("action") == "sso_link" and request.form.get("service") != "ad":
                # The link made: shown once, as the page shows a new password.
                accounts_page._keep("shown_link", {"account": request.form["name"], "service": signin_page.BY_KEY[request.form["service"]]["name"],
                                                   "until": int(time.time()) + 7 * DAY,
                                                   "url": back().replace("/callback", "/open") + "#vT3mQ8r1xYb0Lw6ZkPa2NfHs9DcJe4Ug7oXi5Rt_-Bn"})
            return redirect(url_for("accounts_page"))
        if path == "/opendmtq/admin/signin" and request.method == "POST":
            # What a check asks is answered in its list; anything else by a word, as if done.
            if request.form.get("step") == "check":
                time.sleep(0.2)
                check(request.form)
            else:
                flash(t("db.state_ok"), "ok")
            return redirect(url_for("signin_page"))
        return None


def accounts(path):
    """A few accounts, as a server a while in use has them."""
    con = sqlite3.connect(path)
    people = [("minseo", "2층", 0, 12 * MINUTE, 40), ("haneul.k", "운영 담당", 1, 3 * HOUR, 38), ("dohyun.lee", "", 0, 40 * MINUTE, 21),
              ("seoyeon", "", 0, 2 * HOUR, 21), ("yuna", "옆자리 유나", 0, DAY, 12), ("jiho", "", 1, 2 * DAY, 9), ("taemin", "", 0, None, 2)]
    for name, note, rights, last, days in people:
        con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at, signed_in_at, off, guid) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (name, "external:none", note, rights, ago(days * DAY), ago(last) if last else None, 1 if name == "taemin" else 0))
    con.commit()
    con.close()


if __name__ == "__main__":
    with test_admin.Install() as install:
        accounts(install.db)
        signin_page.rows = lambda: moment(now["name"])
        signin_page.return_url = back
        signin_page.links = lambda: LINKS
        # The server as it runs: healthy, at its address.
        core.server_health = lambda fresh=False: {"ok": True, "https": now["https"], "patch": "0.13.0"}
        stand(admin.app)
        # First of all the service's own checks, so that the stand's paths need no sign-in.
        order = admin.app.before_request_funcs[None]
        order.insert(0, order.pop())
        admin.app.run(host="0.0.0.0", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000, threaded=True)
