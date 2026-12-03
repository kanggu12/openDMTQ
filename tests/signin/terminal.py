#!/usr/bin/env python3
"""The command line's `signin` (cli/opendmtq_cli/signin.py) with the sign-in services tests/signin/run.sh started: a Keycloak and an
OpenLDAP added, tested, tried, linked, changed and removed as an owner types it, with what each says. Runs where check.py does,
whose browser it uses (SSO-122)."""

import argparse
import os
import sys
import urllib.request

sys.path.insert(0, "/cli")

import check
from check import FRIEND, HOME, KEYCLOAK, LOCAL, PASSWORD, Browser, at_keycloak, database, linked
from doors import ready, turned_off
from opendmtq_cli import db, signin
from opendmtq_tools.signin import providers

SECRET = "opendmtq-client-secret"
# Everything a command said, for no secret to be in it.
everything = []


class Place(db.Place):
    """This server's own install, as the command line on the server PC sees it."""

    def values(self):
        return {"PUBLIC_HOST": os.environ["PUBLIC_HOST"]}

    def environ(self):
        return {"OPENDMTQ_DB": "/data/dmtq.db3", "OPENDMTQ_STATE": "/data"}

    def fetch(self, path, token=None):
        with urllib.request.urlopen(LOCAL + path, timeout=10) as r:
            return r.status, r.read().decode()

    def rows(self, pairs):
        for label, value in pairs:
            self.say(f"{label}: {value[0] if isinstance(value, tuple) else value}")

    def ok(self, msg):
        self.say("ok " + msg)

    def warn(self, msg):
        self.say("note " + msg)

    def say(self, msg=""):
        said.append(msg)

    def die(self, msg):
        self.say("error " + msg)
        raise SystemExit(1)


said = []


def typed(*argv):
    """A command as it is typed: (its exit status, what it said)."""
    parser = argparse.ArgumentParser()
    signin.add_commands(parser.add_subparsers(), lambda name, args: signin.dispatch(signin.SignIn(Place(), db.InProcess()), name, args))
    said.clear()
    args = parser.parse_args(["signin", *argv])
    try:
        status = args.fn(args)
    except SystemExit as e:
        status = e.code
    everything.extend(said)
    return status, "\n".join(said)


def opened(browser, url):
    """A one-time address opened, as its page does it: with what only this browser has from it, and the key behind the #."""
    _, fields = browser.go(url.partition("#")[0]).form()
    return browser.go("/opendmtq/sso/open", {**fields, "key": url.partition("#")[2]})


def secret(name, text):
    """A file with a secret in its first line."""
    path = "/tmp/" + name
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return path


def main():
    """SSO-122."""
    ready()
    client, wrong, reader = secret("client", SECRET), secret("wrong", "not-it"), secret("reader", PASSWORD)
    keycloak = ("add", "keycloak", "--name", "Studio", "--address", KEYCLOAK, "--realm", "main", "--client-id", "opendmtq")
    status, text = typed(*keycloak, "--client-secret-file", client)
    check.check("terminal: without its authority's certificate it stops at the encryption, and nothing is added",
                status == 1 and text.endswith("Nothing was added.") and "authority" in text and "ok " in text, text)
    status, text = typed(*keycloak, "--ca", "/tls/ca.pem", "--client-secret-file", wrong)
    check.check("terminal: so does a wrong secret", status == 1 and "note Client ID and secret" in text, text)
    whole = (*keycloak, "--ca", "/tls/ca.pem", "--client-secret-file", client, "--group", "players", "--admin-group", "opendmtq-admins")
    # (Only the first service's is, also after a run that was stopped in its middle.)
    there = check.KeycloakAdmin()
    here = there.call("GET", "/clients?clientId=opendmtq")[0]
    here["redirectUris"] = [u for u in here["redirectUris"] if u.endswith("/callback/keycloak")]
    there.call("PUT", "/clients/" + here["id"], here)
    status, text = typed(*whole)
    back_to = text.partition("Redirect address: ")[2].partition("\n")[0]
    check.check("terminal: and before its redirect address is registered there, which it says first", status == 1 and "note Redirect address: " in text
                and back_to.startswith(HOME + "/opendmtq/sso/callback/keycloak-"), text)
    # Registered as the owner does it at Keycloak.
    there.call("PUT", "/clients/" + here["id"], {**here, "redirectUris": here["redirectUris"] + [back_to]})
    status, text = typed(*whole)
    with database() as con:
        studio = next((p for p in providers.listed(con) if p.name == "Studio"), None)
    check.check("terminal: Keycloak is tested step by step, added and in use",
                status == 0 and "ok Redirect address: " + back_to in text and "ok People can now sign in with Studio." in text
                and studio is not None and studio.on, text)
    # A sign-in of the owner's own, by the address the command gives.
    status, text = typed("try", "Studio")
    url = text.partition("Open once: ")[2].partition("\n")[0]
    browser = Browser()
    away = opened(browser, url)
    back = at_keycloak(browser, away.to, "juno")
    check.keep("codes", back.query.get("code"))
    page = browser.go(back.to)
    check.check("terminal: the address it gives goes there and back, and says who it was", url.startswith(HOME + "/opendmtq/sso/open#") and page.status == 200
                and "juno" in page.text, f"{away!r} {back!r} {page!r}")
    # An account's person there, by a one-time address of their own.
    status, text = typed("link", FRIEND, "Studio")
    browser = Browser()
    # Whose account is linked to what, and the button that goes there.
    _, fields = opened(browser, text.partition(": ")[2].partition("\n")[0]).form()
    away = browser.go("/opendmtq/sso/open", fields)
    back = at_keycloak(browser, away.to, "hara")
    check.keep("codes", back.query.get("code"))
    # Who it would be linked to, and the button that links them.
    browser.go(*browser.go(back.to).form())
    check.check("terminal: an account is linked by the address its person opens", linked(studio).get("hara") == FRIEND, f"{text} {linked(studio)}")
    status, text = typed("list", "Studio")
    check.check("terminal: its state, its people and its last sign-ins", status == 0 and "Studio: In use" in text and "Who can sign in: Members of players" in text
                and "Linked accounts: 1" in text and "juno" in text, text)
    status, text = typed("unlink", FRIEND, "Studio")
    check.check("terminal: the link taken away", status == 0 and FRIEND not in linked(studio).values(), text)
    # A directory, with one person looked up before it is added.
    status, text = typed("add", "openldap", "--name", "Books", "--address", "ldap.example.test", "--base", "ou=people,dc=example,dc=test",
                         "--bind-dn", "cn=reader,ou=services,dc=example,dc=test", "--bind-password-file", reader, "--ca", "/tls/ca.pem", "--login", "juno", "--off")
    check.check("terminal: OpenLDAP with one of its people looked up, left off", status == 0 and "ok juno" in text and "players" in text and "Books is added, and off." in text, text)
    status, text = typed("change", "Books", "--who", "linked", "--doors", "site")
    check.check("terminal: who may sign in and where, changed", (status, text) == (0, "ok Books is changed."), text)
    status, text = typed("order", "Books", "Studio")
    check.check("terminal: another order", text.startswith("1: Books\n2: Studio"), text)
    for name in ("Books", "Studio"):
        status, text = typed("remove", name, "--yes")
        check.check(f"terminal: {name} removed", (status, text) == (0, f"ok {name} is removed."), text)
    there.call("PUT", "/clients/" + here["id"], here)
    check.check("terminal: no command said a secret", not any(s in line for line in everything for s in (SECRET, PASSWORD)))


if __name__ == "__main__":
    try:
        main()
    finally:
        for service in turned_off:
            check.turn(service, True)
    sys.exit(1 if check.failures else 0)
