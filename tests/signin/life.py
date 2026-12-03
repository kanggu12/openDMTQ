#!/usr/bin/env python3
"""Who can sign in to a server with sign-in services, after each thing that happens to a server in its life (tests/signin/life.sh
and life_host.sh bring them about and run this where the admin pages run, with their own settings): the owner and an account of the server's own
always; the people of Keycloak and of OpenLDAP, by the same accounts as before; and what their tiles say, and what has to be done,
where they cannot. The browser and its way through Keycloak are tests/signin/check.py's.

Usage: life.py new WHEN                 no service is set and no account is made: the owner signs in
       life.py first WHEN               the same, with an account of the server's own, which signs in too
       life.py set WHEN                 both services added, the return address registered at Keycloak; then as "all"
       life.py all WHEN                 everyone signs in, to the accounts they had
       life.py secrets WHEN             the services' secrets are another server's: nobody through them, the others as ever; then
                                        the two are typed again, and everyone as before
       life.py moved WHEN               the server has another address: Keycloak does not take its return address until it is
                                        registered there, the directory's people sign in as ever
       life.py deleted WHEN             the database was deleted: the services are there, the accounts and whose they were are not
       life.py visited WHEN             the same, and people sign in, on a server that has no account of its own meanwhile
       life.py anew WHEN                both services set up again on a server that had them, where people then sign in
       life.py back WHEN                a backup restored there: everyone to the accounts of the backup, one of each service
       life.py backup WHEN              a backup made on the Backups page, its name the last line
       life.py restore WHEN NAME [SERVICE ...]   that backup restored there, which names these services' secrets as left to enter
       life.py move WHEN KIND [HOST PASSWORD]   the data moved on the Server page: to a MariaDB server (mysql) or back to the file (sqlite)
       life.py stop WHEN                the server stopped on the Maintenance page"""

import json
import re
import sys
import time

import check as ways
from check import Browser, accounts, change, check, database, linked, said, told, through, tried
from opendmtq_tools import owner
from opendmtq_tools.signin import handoff, providers

# The people, with what each is called at their service and here: an admin by Keycloak's group, a player by OpenLDAP's.
SENA, JUNO = "sena", "juno"


def services():
    """The two by name, {} for none."""
    with database() as con:
        return {p.name: p for p in providers.listed(con)}


def known_to(page):
    """The account a page of the site names, "" for none."""
    return next((name for name in [*accounts(), ways.OWNER] if re.search(rf">\s*{re.escape(name)}\s*<", page.text)), "")


def in_by_password(user, password):
    """Whom the players' site knows a browser as after its form, "" for nobody."""
    browser = Browser()
    browser.go("/opendmtq/login.php")
    browser.go("/opendmtq/login.php", {"user": user, "password": password, "next": "/opendmtq/"})
    return known_to(browser.go("/opendmtq/me.php"))


def those_of_the_server(when):
    """The owner, at both, and the server's own account: whatever the services are."""
    check(f"{when}: the owner signs in to the admin pages", ways.owner_in())
    page = Browser()
    page.go("/opendmtq/admin/login", {"name": ways.OWNER, "password": ways.OWNER_PASSWORD})
    check(f"{when}: and the Sign-in page opens", page.go("/opendmtq/admin/signin").status == 200)
    got = in_by_password(ways.OWNER, ways.OWNER_PASSWORD)
    check(f"{when}: the owner signs in to the players' site", got == ways.OWNER, got)
    if ways.FRIEND in accounts():
        got = in_by_password(ways.FRIEND, ways.FRIEND_PASSWORD)
        check(f"{when}: an account of the server's own signs in", got == ways.FRIEND, got)


def friend():
    """The server's own account made, where it is not there."""
    with database() as con:
        if con.value("SELECT COUNT(*) FROM SiteUser WHERE name = ?", (ways.FRIEND,)) == 0:
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES (?, ?, '', 0, ?)",
                        (ways.FRIEND, owner.password_hash(ways.FRIEND_PASSWORD), int(time.time())))


def register(provider):
    """The address people come back to, put among those that the service takes at Keycloak, as its administrator does."""
    with database() as con:
        back = handoff.return_url(ways.HOME, provider.key)
    admin = ways.KeycloakAdmin()
    client = admin.call("GET", "/clients?clientId=opendmtq")[0]
    admin.call("PUT", "/clients/" + client["id"], {**client, "redirectUris": sorted({*client["redirectUris"], back})})


def tiles(when, problem, moved=False):
    """What the two tiles go by."""
    with database() as con:
        got = {p.name: (p.on, p.problem(con), providers.return_state(p, handoff.return_url(ways.HOME, p.key))["moved"] if p.key else False)
               for p in providers.listed(con)}
    check(f"{when}: the tiles say {problem or 'nothing is wrong'}{', and that the address is another' if moved else ''}",
          got == {"Office": (True, problem, moved), "Library": (True, problem, False)}, got)


def everyone(when):
    """Everyone signs in, to the accounts they have had from the first time, with the rights their groups give them."""
    those_of_the_server(when)
    tiles(when, "")
    office, library = services()["Office"], services()["Library"]
    browser, hand = through(office, "site", SENA)
    check(f"{when}: Keycloak's person signs in to the players' site", ways.at_site(browser, hand) == SENA, repr(hand))
    browser, back = through(office, "admin", SENA)
    check(f"{when}: and, by their group, to the admin pages", back.to == "/opendmtq/admin/" and browser.go("/opendmtq/admin/accounts").status == 200,
          repr(back))
    got = said(JUNO)
    check(f"{when}: the directory's person signs in", got == ("ok", "", JUNO), got)
    have = {name: rights for name, rights in accounts().items() if name.startswith((SENA, JUNO))}
    check(f"{when}: to the accounts they had, and no other", have == {SENA: True, JUNO: False}
          and (linked(office), linked(library)) == ({SENA: SENA}, {JUNO: JUNO}), (have, linked(office), linked(library)))


def new(when):
    """A server with no service: as a server always was."""
    those_of_the_server(when)
    with database() as con:
        check(f"{when}: no service is set and none is asked", services() == {} and not handoff.asks_directories(con, "anybody", None))
    page = Browser().go("/opendmtq/login.php")
    check(f"{when}: the site's sign-in page names none", page.status == 200 and "sso/start" not in page.text)


def first(when):
    """The same, with an account of the server's own."""
    friend()
    new(when)


def added():
    """Both services, as an owner adds them: Keycloak's."""
    office = ways.add("keycloak", "Office", {"address": ways.KEYCLOAK, "realm": "main", "client_id": "opendmtq"},
                      {"client_secret": "opendmtq-client-secret"}, rules=ways.rules("/players/regulars"))
    ways.add("openldap", "Library", {"address": "ldap.example.test", "base": "ou=people,dc=example,dc=test",
                                     "bind_dn": "cn=reader,ou=services,dc=example,dc=test"}, {"bind_password": ways.PASSWORD}, rules=ways.rules("regulars"))
    return office


def set_up(when):
    """Both services added, and the address that people come back to registered."""
    office = added()
    got = tried(office)
    check(f"{when}: Keycloak's test says that the return address is not registered there yet", got.get("return") == ("bad", "return_refused"), got)
    register(office)
    got = tried(office)
    check(f"{when}: and passes once it is", got.pop("person")[0] == "ask" and all(state == "ok" for state, _ in got.values()), got)
    everyone(when)


def of_another_server(when, moved=True):
    """The services came with another server's data, or without the key their secrets are kept by: the secrets cannot be read here.
    moved: this server's address is another than the one that data knows as registered."""
    those_of_the_server(when)
    with database() as con:
        check(f"{when}: each tile says that its secret has to be typed", {p.name: p.problem(con) for p in providers.listed(con)}
              == {"Office": "secret_unreadable", "Library": "secret_unreadable"})
    office, library = services()["Office"], services()["Library"]
    register(office)
    browser, back = through(office, "site", SENA)
    check(f"{when}: Keycloak's person reads that the service does not work now", (back.status, told(browser, back)) == (503, ways.NOT_ANSWERING), repr(back))
    check(f"{when}: the directory's person is not signed in, nor told that the password is wrong", said(JUNO)[:2] == ("down", "secret_unreadable"),
          said(JUNO))
    change(office, secrets={"client_secret": "opendmtq-client-secret"})
    change(library, secrets={"bind_password": ways.PASSWORD})
    tiles(f"{when}, the two secrets typed", "", moved=moved)
    # (The first sign-in that comes back is what tells the tile that this server's address is registered there.)
    through(office, "site", SENA)
    everyone(f"{when}, the two secrets typed")


def at_another_address(when):
    """The server is reached at another address than the one that is registered at Keycloak."""
    those_of_the_server(when)
    tiles(when, "", moved=True)
    office = services()["Office"]
    _, back = through(office, "site", SENA)
    check(f"{when}: Keycloak takes nobody back to an address it does not know, and says so itself",
          back.status == 400 and "redirect_uri" in back.text and not back.to, repr(back))
    check(f"{when}: the directory's person signs in as ever", said(JUNO) == ("ok", "", JUNO), said(JUNO))
    got = tried(office)
    check(f"{when}: the service's test names the return address", got.get("return") == ("bad", "return_refused"), got)
    register(office)
    # (What tells the tile so, as above.)
    through(office, "site", SENA)
    everyone(f"{when}, registered at Keycloak")


def emptied(when):
    """The database was deleted with everyone's accounts: the services are the server's setup, as its address is."""
    check(f"{when}: no account and nobody's link is left", accounts() == {} and all(linked(p) == {} for p in services().values()), accounts())
    tiles(when, "")
    friend()
    everyone(f"{when}, everyone for the first time")


def visited(when):
    """The database was deleted, and the first who come are people of the services: their first sign-ins make accounts again."""
    check(f"{when}: no account and nobody's link is left", accounts() == {} and all(linked(p) == {} for p in services().values()), accounts())
    everyone(when)


def anew(when):
    """Both services set up again, by the names they had, on a server with nothing of its own."""
    check(f"{when}: no account and no service is there", accounts() == {} and services() == {}, (accounts(), list(services())))
    register(added())
    everyone(when)


def back(when):
    """Where people had signed in before the restore: each has the account of the backup, and the server's own is there again."""
    check(f"{when}: one of each service, and the server's own account", sorted(services()) == ["Library", "Office"] and ways.FRIEND in accounts(),
          (sorted(services()), accounts()))
    everyone(when)


def status(path):
    """What an address of the server answers, 0 for nobody there."""
    try:
        return Browser().go(path).status
    except OSError:
        return 0


def answers(seconds=300):
    """Whether the site and the admin pages answer, waited for: five minutes, as a server under Wine starts slowly."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if status("/opendmtq/health.php") == 200 and status("/opendmtq/admin/login") == 200:
            return True
        time.sleep(1)
    return False


class Pages:
    """The admin pages with the owner signed in, for what is done there."""

    def __init__(self):
        self.browser = Browser()
        # What the last page said that has to be done, None where a longer job's own log says it.
        self.bad = None
        self.browser.go("/opendmtq/admin/login", {"name": ways.OWNER, "password": ways.OWNER_PASSWORD})

    def send(self, page, to, **form):
        """A page's form sent: the answer."""
        token = re.search(r'name="csrf" value="([^"]*)"', self.browser.go("/opendmtq/admin/" + page).text).group(1)
        return self.browser.go("/opendmtq/admin/" + to, {"csrf": token, **form})

    def press(self, page, to, **form):
        """The same: how the job that it starts ended."""
        hand = self.send(page, to, **form)
        job = hand.query.get("job")
        if not job:
            # A short one is over when the page comes back, which says what went wrong, or that it is done and what is left to do.
            text = self.browser.go(hand.to).text
            self.bad = [words.strip() for words in re.findall(r'class="flash bad"[^>]*>([^<]*)', text)]
            return "done" if not self.bad or 'class="flash ok"' in text else self.bad[0]
        state = "running"
        # Ten minutes: under Wine every program starts slowly.
        for _ in range(600):
            try:
                state = json.loads(self.browser.go("/opendmtq/admin/jobs/" + job).text)
            except (OSError, ValueError):
                # The server starts again meanwhile.
                state = {"state": "running"}
            if state["state"] != "running":
                break
            time.sleep(1)
        return "done" if state["state"] == "done" else state


def backups():
    """The backups the page lists, newest first."""
    return re.findall(r"/opendmtq/admin/backups/([^\"/]+\.tar\.gz)", Pages().browser.go("/opendmtq/admin/backups").text)


def back_up(when):
    """A backup made on the Backups page."""
    before = set(backups())
    got = Pages().press("backups", "backups", action="create")
    made = [name for name in dict.fromkeys(backups()) if name not in before]
    check(f"{when}: a backup made on the Backups page", got == "done" and len(made) == 1, (got, made))
    print(made[0] if made else "")


def restore(when, name, *unreadable):
    """A backup of the Backups page restored there; unreadable: the services whose secret the page asks for again."""
    pages = Pages()
    got = pages.press("backups", "backups/" + name, action="restore")
    check(f"{when}: restored on the Backups page", got == "done", got)
    if pages.bad is not None:
        check(f"{when}: {'the page names each secret to be entered again' if unreadable else 'nothing is left to do'}",
              len(pages.bad) == len(unreadable) and all(any(one in words for words in pages.bad) for one in unreadable), pages.bad)


def started():
    """Which process of the admin pages answers, "" for none: another one after a restart."""
    try:
        return Browser().go("/opendmtq/admin/setup/ping").text
    except OSError:
        return ""


def move(when, kind, host="", password=""):
    """The server's data moved on the Server page, which starts the server again on the new database."""
    before = started()
    there = {"by": "fields", "host": host, "port": "3306", "name": "opendmtq", "user": "opendmtq", "password": password, "tls": "prefer"}
    hand = Pages().send("server", "server/settings/db/move", kind=kind, **(there if host else {}))
    end = time.monotonic() + 600
    while "job" in hand.query and time.monotonic() < end and started() in ("", before):
        time.sleep(1)
    check(f"{when}: the server starts again on it", "job" in hand.query and started() not in ("", before), repr(hand))


def stop(when):
    """The server stopped as its owner stops one that runs in a window."""
    hand = Pages().send("maintenance", "server/stop")
    end = time.monotonic() + 120
    while time.monotonic() < end and status("/opendmtq/health.php"):
        time.sleep(1)
    check(f"{when}: nothing answers any more", hand.status == 200 and status("/opendmtq/health.php") == 0, repr(hand))


if __name__ == "__main__":
    stage, name, *more = sys.argv[1:]
    print(f"-- {name}", flush=True)
    check(f"{name}: the server answers", answers())
    {"new": new, "first": first, "set": set_up, "all": everyone, "secrets": of_another_server, "keyless": lambda when: of_another_server(when, moved=False), "moved": at_another_address, "deleted": emptied,
     "visited": visited, "anew": anew, "back": back, "backup": back_up, "restore": restore, "move": move, "stop": stop}[stage](name, *more)
    sys.exit(1 if ways.failures else 0)
