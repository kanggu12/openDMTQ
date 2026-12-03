#!/usr/bin/env python3
"""The players' site and the PC client's requests with the sign-in services tests/signin/run.sh started: what the site's own
pages (login.php, client.php, me.php) do with a person of Keycloak or of a directory. What the admin service answers them is
check.py's, whose browser and services this uses.

Usage: doors.py site                    an ID and a password of a directory on the sign-in page, a sign-in by a service's
                                        button, MY PAGE, signing out (SSO-107 to SSO-112, SSO-129)
       doors.py client                  the PC client's requests (SSO-113 to SSO-116)
       doors.py alone                   the same while the admin service is stopped (SSO-117)
Runs where check.py does."""

import html
import json
import re
import secrets
import sys
import time

import check
from check import HOME, OWNER, PASSWORD, WRONG, Browser, database, last, linked, through
from opendmtq_tools import owner
from opendmtq_tools.signin import flows, links, providers

# An account of this server's own with its password alone: check.py links its own to services on the way.
FRIEND, FRIEND_PASSWORD = "neighbour", "neighbours-own-pass"
# The services that were on and are off while this runs.
turned_off = []

LOGIN = "/opendmtq/login.php"
CLIENT = "/opendmtq/client.php?"


def ready():
    """The services, made where check.py has not made them, Keycloak before OpenLDAP, and the account of this server's own:
    (Keycloak, OpenLDAP). Every other is off meanwhile: two directories know the same people."""
    with database() as con:
        if not con.value("SELECT COUNT(*) FROM SiteUser WHERE name = ?", (FRIEND,)):
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES (?, ?, '', 0, ?)",
                        (FRIEND, owner.password_hash(FRIEND_PASSWORD), int(time.time())))
        here = {p.name: p for p in providers.listed(con)}
    for name, one in here.items():
        if name not in ("Office", "Library") and one.on:
            check.turn(one, False)
            turned_off.append(one)
    office, library = here.get("Office") or check.add_keycloak(), here.get("Library") or check.add_library()
    with database() as con:
        providers.order(con, [office.id, library.id])
    return office, library


def forget_tries():
    """The site's record of wrong passwords emptied: every one of this run comes from one address."""
    with database() as con:
        con.execute("DELETE FROM SignInTry")


def tries():
    """How many wrong passwords the site has counted."""
    with database() as con:
        return con.value("SELECT COUNT(*) FROM SignInTry WHERE door = 'site'")


def sign_in(user, password, browser=None, to="/opendmtq/"):
    """The sign-in page's form sent: (the browser, the answer)."""
    browser = browser or Browser()
    return browser, browser.go(LOGIN + "?next=" + to, {"user": user, "password": password, "next": to})


def said(answer):
    """The words of the sign-in page's red box, "" without one."""
    found = re.search(r'<p class="error" role="alert">(.*?)</p>', answer.text, re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", found.group(1))) if found else ""


def account(browser):
    """Whom the site knows a browser as, and how they sign in: MY PAGE's JSON."""
    return json.loads(browser.go("/opendmtq/me.php?json").text).get("account") or {}


def ban(name, reason):
    """The account's player banned (one made for it), or let in again with reason None."""
    with database() as con:
        guid = con.value("SELECT guid FROM SiteUser WHERE name = ?", (name,))
        if guid is None:
            guid = 1 + int(con.value("SELECT MAX(CAST(guid AS INTEGER)) FROM Member") or 1000)
            con.execute("INSERT INTO Member (id, guid, udid, nickname) VALUES (?, ?, ?, ?)", (guid, guid, secrets.token_hex(8), "banned-one"))
            con.execute("UPDATE SiteUser SET guid = ? WHERE name = ?", (guid, name))
        con.execute("DELETE FROM PlayerBan WHERE guid = ?", (guid,))
        if reason:
            con.execute("INSERT INTO PlayerBan (guid, reason, since, by) VALUES (?, ?, ?, 'admin')", (guid, reason, int(time.time())))


def switch(name, off):
    """An account switched off or on."""
    with database() as con:
        con.execute("UPDATE SiteUser SET off = ? WHERE name = ?", (int(off), name))


# ------------------------------------------------------------------------------------------------ the sign-in page

def by_password(library):
    """SSO-107, SSO-108: a directory's ID and password in the site's form."""
    forget_tries()
    page = Browser().go(LOGIN)
    check.check("site: the page says whose ID and password work in it too, and has Keycloak's button", "The ID and password of Library" in html.unescape(page.text)
                and re.search(r'class="way-button" href="/opendmtq/sso/start\?provider=\w+&amp;door=site', page.text), page.text[-900:])
    browser, answer = sign_in("juno", PASSWORD, to="/opendmtq/ranking.php")
    who = linked(library).get("juno")
    check.check("site: a directory's person signs in, on to the page they asked for", (answer.status, answer.to) == (303, "/opendmtq/ranking.php")
                and who and account(browser).get("id") == who, f"{answer!r} {who} {account(browser)}")
    mine = account(browser)
    check.check("MY PAGE: how the account signs in, and that it has no password here", mine.get("password") is False
                and mine.get("sign_in") == [{"name": "Library", "as": "juno"}], mine)
    page = html.unescape(browser.go("/opendmtq/me.php?tab=account").text)
    check.check("MY PAGE: its line, and where the password is changed in place of the forms", "Signs in with" in page
                and "Changed at Library" in page and 'id="me-new"' not in page, page[-1200:])
    for do, form in (("password", {"current": PASSWORD, "password": "another-1", "password2": "another-1"}), ("id", {"id": "other", "current": PASSWORD})):
        got = browser.go(f"/opendmtq/me.php?json&do={do}", form)
        check.check(f"MY PAGE: a new {do} of an account without a password here is refused", got.status == 409 and '"no_password"' in got.text, repr(got))
    browser, answer = sign_in("juno", PASSWORD, to="/apk")
    check.check("site: from the download's link, on to the page that starts it", answer.to == "/opendmtq/download.php" and browser.cookie("opendmtq_dl_start"), repr(answer))
    # What does not go through, in words.
    check.check("site: none of the right ones is counted as a guess", tries() == 0, tries())
    _, answer = sign_in("mina", PASSWORD)
    check.check("site: a person in no allowed group reads so, and it was no guess", said(answer) == "mina of Library may not sign in to this server." and tries() == 0,
                f"{said(answer)!r} {tries()}")
    _, answer = sign_in("bora", PASSWORD)
    check.check("site: a person whose password there ran out reads so", said(answer) == "Set a new password at Library first.", repr(said(answer)))
    before = tries()
    _, answer = sign_in("sena", WRONG)
    check.check("site: a wrong password there is a wrong one here, counted", said(answer) == "Wrong ID or password." and tries() == before + 1, f"{said(answer)!r} {tries()}")
    # This server's own accounts are no business of a directory's.
    before = last(library)
    browser, answer = sign_in(FRIEND, FRIEND_PASSWORD)
    wrong = sign_in(FRIEND, WRONG)[1]
    owners = sign_in(OWNER, WRONG)[1]
    check.check("site: an account's own password signs it in, and neither its wrong one nor the owner's goes to a directory", answer.status == 303
                and said(wrong) == said(owners) == "Wrong ID or password." and last(library) == before, f"{answer!r} {wrong!r} {owners!r} {last(library)}")
    page = browser.go("/opendmtq/me.php?tab=account").text
    check.check("MY PAGE: an account with its password alone has no new line", "Signs in with" not in page and 'id="me-new"' in page and account(browser)["sign_in"] == [], "")
    forget_tries()


def new_id(browser, name, password=FRIEND_PASSWORD):
    """MY PAGE's change of the ID: what it answers, "" for done."""
    got = json.loads(browser.go("/opendmtq/me.php?json&do=id", {"id": name, "current": password}).text)
    return (got.get("error") or {}).get("code", "")


def an_id_of_somebodys():
    """SSO-129: an ID that a directory in use knows is nobody else's, whose person has no account here yet."""
    forget_tries()
    browser, _ = sign_in(FRIEND, FRIEND_PASSWORD)
    before = tries()
    got = new_id(browser, "mina")
    check.check("MY PAGE: the ID of somebody in a directory is taken, and counted as a try", got == "id_taken" and account(browser).get("id") == FRIEND
                and tries() == before + 1, f"{got} {account(browser)} {tries()}")
    got = new_id(browser, "nobodys-id")
    check.check("MY PAGE: one that no directory knows is not", got == "" and account(browser).get("id") == "nobodys-id", f"{got} {account(browser)}")
    got = new_id(browser, FRIEND)
    check.check("MY PAGE: and back", got == "" and account(browser).get("id") == FRIEND, f"{got} {account(browser)}")
    forget_tries()


def by_button(office):
    """SSO-109 to SSO-112: a sign-in by Keycloak's button, the one-time sign-in it comes back with, and signing out."""
    browser, hand = through(office, "site", "juno", next="/opendmtq/live.php")
    to, form = hand.form()
    name = linked(office).get("juno")
    done = browser.go(to, form)
    check.check("site: back from Keycloak, signed in and on to the page asked for, the sign-in in a form's body alone", (to, done.status, done.to) == (LOGIN, 303, "/opendmtq/live.php")
                and name and account(browser).get("id") == name, f"{to} {done!r} {account(browser)}")
    again = Browser().go(to, form)
    check.check("site: that sign-in works once", again.status == 200 and "used already" in said(again), repr(again))
    _, hand = through(office, "site", "juno", next="/windows")
    to, form = hand.form()
    other = Browser()
    got = other.go(to, form, Origin="https://elsewhere.example")
    check.check("site: posted from another site it signs nobody in", got.status == 303 and got.to.startswith(LOGIN) and not account(other), repr(got))
    browser = Browser()
    got = browser.go(to, form)
    check.check("site: from the link for computers, on to its part of the page", got.to == "/opendmtq/download.php#computer", repr(got))
    # A banned player's account, then one that was switched off in the meantime.
    ban(name, "Played with someone else's phone")
    _, hand = through(office, "site", "juno")
    to, form = hand.form()
    got = Browser().go(to or LOGIN, form)
    check.check("site: a banned player reads the owner's reason", "Played with someone else's phone" in said(got), f"{hand!r} {got!r}")
    ban(name, None)
    _, hand = through(office, "site", "juno")
    to, form = hand.form()
    switch(name, True)
    got = Browser().go(to, form)
    check.check("site: an account switched off in that minute is not signed in", said(got) == "This account is disabled and cannot sign in.", repr(got))
    switch(name, False)
    # Signing out: straight home, or by the service where it is set to sign out there too.
    browser, hand = through(office, "site", "juno")
    browser.go(*hand.form())
    check.change(office, settings={"sign_out_there": False})
    got = browser.go(LOGIN + "?logout", {})
    check.check("site: signed out, straight home", got.to == "/opendmtq/" and not account(browser), repr(got))
    check.change(office, settings={"sign_out_there": True})
    browser, hand = through(office, "site", "juno")
    browser.go(*hand.form())
    got = browser.go(LOGIN + "?logout", {})
    there = browser.go(got.to)
    check.check("site: signed out by the service where that is set", got.to == "/opendmtq/sso/out?door=site" and there.to.startswith(check.KEYCLOAK), f"{got!r} {there!r}")
    check.change(office, settings={"sign_out_there": False})


def site():
    """The sign-in page's part."""
    office, library = ready()
    by_password(library)
    an_id_of_somebodys()
    by_button(office)


# ------------------------------------------------------------------------------------------------ the PC client

def ask(what, form=None, browser=None, **headers):
    """One of the PC client's requests: (status, the answer, the browser)."""
    browser = browser or Browser()
    got = browser.go(CLIENT + what, form, **headers)
    return got.status, json.loads(got.text), browser


def code_for(office, who):
    """A sign-in of who's through Keycloak for a PC client, up to its code: (the code, the verifier)."""
    verifier = secrets.token_urlsafe(48)
    _, back = through(office, "launcher", who, port=51235, challenge=flows.challenge_of(verifier))
    return back.query.get("code", repr(back)), verifier


def client():
    """SSO-113 to SSO-116."""
    office, library = ready()
    forget_tries()
    status, about, _ = ask("about")
    check.check("PC client: the services that serve it, in order, and nothing of their settings", status == 200 and about.get("providers") == [
        {"id": office.id, "name": "Office", "preset": "keycloak", "kind": "oidc"}, {"id": library.id, "name": "Library", "preset": "openldap", "kind": "ldap"}], about)
    check.change(library, doors=["site"])
    check.check("PC client: one that does not serve it is not named", library.id not in [p["id"] for p in ask("about")[1]["providers"]], "")
    check.change(library, doors=["admin", "site", "launcher"])
    # Through the browser.
    code, verifier = code_for(office, "juno")
    name = linked(office)["juno"]
    status, got, browser = ask("sso", {"code": code, "verifier": verifier})
    check.check("PC client: the code and its verifier sign it in as that account, by the service's name", (status, got.get("account"), got.get("provider")) == (200, name, "Office")
                and got["expires"] > time.time() + 29 * 86400 and account(browser).get("id") == name, f"{status} {got}")
    check.check("PC client: the code works once", ask("sso", {"code": code, "verifier": verifier})[:2] == (400, {"error": "code"}), "")
    code, verifier = code_for(office, "juno")
    wrong = ask("sso", {"code": code, "verifier": secrets.token_urlsafe(48)})[:2]
    check.check("PC client: a code with another verifier signs nobody in, and is gone", wrong == (400, {"error": "code"})
                and ask("sso", {"code": code, "verifier": verifier})[:2] == wrong, wrong)
    for form in ({}, {"code": "x", "verifier": "y"}, {"code": secrets.token_urlsafe(32), "verifier": verifier}, {"code": code, "verifier": "é" * 50}):
        check.check(f"PC client: {sorted(form)} that are none", ask("sso", form)[:2] == (400, {"error": "code"}), ask("sso", form))
    code, verifier = code_for(office, "juno")
    check.check("PC client: asked for with a GET, or from another site's page", ask("sso")[0] == 405
                and ask("sso", {"code": code, "verifier": verifier}, Origin="https://elsewhere.example")[:2] == (403, {"error": "cross-site"}), "")
    ban(name, "Played with someone else's phone")
    got = ask("sso", {"code": code, "verifier": verifier})[:2]
    check.check("PC client: a banned player's account, with the reason", got == (403, {"error": "banned", "reason": "Played with someone else's phone", "until": None}), got)
    ban(name, None)
    code, verifier = code_for(office, "juno")
    switch(name, True)
    got = ask("sso", {"code": code, "verifier": verifier})[:2]
    check.check("PC client: an account that is off", got == (403, {"error": "off"}), got)
    switch(name, False)
    # By its form: a directory's ID and password.
    status, got, browser = ask("signin", {"user": "juno", "password": PASSWORD})
    check.check("PC client: a directory's ID and password", (status, got.get("account"), got.get("provider")) == (200, linked(library)["juno"], "Library")
                and account(browser).get("id") == got["account"], f"{status} {got}")
    got = ask("signin", {"user": "mina", "password": PASSWORD})[:2]
    check.check("PC client: a person there who may not sign in here", got == (403, {"error": "not_allowed", "why": "rules_refuse", "name": "Library"}), got)
    got = ask("signin", {"user": "juno", "password": WRONG})[:2]
    check.check("PC client: a wrong password there", got == (401, {"error": "wrong"}), got)
    status, got, _ = ask("signin", {"user": FRIEND, "password": FRIEND_PASSWORD})
    check.check("PC client: an account of this server's own, as before", status == 200 and set(got) == {"account", "expires"}, f"{status} {got}")
    forget_tries()


# ------------------------------------------------------------------------------------------------ without the admin service

def alone():
    """SSO-117: the admin service stopped. This server's own accounts sign in as ever; a person of a directory is told, and that a
    password here was wrong stays counted."""
    _, library = ready()
    forget_tries()
    began = time.monotonic()
    _, answer = sign_in(FRIEND, FRIEND_PASSWORD)
    check.check(f"alone: an account's own password signs it in at once ({time.monotonic() - began:.1f} s)", answer.status == 303 and time.monotonic() - began < 2, repr(answer))
    began = time.monotonic()
    _, answer = sign_in("juno", PASSWORD)
    took = time.monotonic() - began
    check.check(f"alone: a directory's person is told that it does not answer ({took:.1f} s), and it was no guess", said(answer).startswith("The sign-in service cannot be used right now.")
                and took < 6 and tries() == 0, f"{said(answer)!r} {took} {tries()}")
    got = ask("signin", {"user": "juno", "password": PASSWORD})[:2]
    check.check("alone: so is the PC client", got == (503, {"error": "provider_down", "name": ""}), got)
    with database() as con:
        links.link(con, library.id, "a-person-there", FRIEND, FRIEND)
    _, answer = sign_in(FRIEND, WRONG)
    check.check("alone: a wrong password of an account that has one here stays counted", said(answer).startswith("The sign-in service cannot be used right now.") and tries() == 1,
                f"{said(answer)!r} {tries()}")
    with database() as con:
        links.unlink(con, library.id, FRIEND)
    browser, _ = sign_in(FRIEND, FRIEND_PASSWORD)
    began = time.monotonic()
    got = [new_id(browser, "mina"), new_id(browser, FRIEND)]
    check.check(f"alone: a new ID is taken by nobody whose directory cannot be asked ({time.monotonic() - began:.1f} s)", got == ["", ""]
                and account(browser).get("id") == FRIEND and time.monotonic() - began < 10, got)
    got = browser.go(LOGIN + "?logout", {})
    check.check("alone: signing out needs nobody else", got.to == "/opendmtq/" and not account(browser), repr(got))
    forget_tries()


if __name__ == "__main__":
    try:
        {"site": site, "client": client, "alone": alone}[sys.argv[1]]()
    finally:
        for service in turned_off:
            check.turn(service, True)
    sys.exit(1 if check.failures else 0)
