"""The sign-in services from a terminal, as the admin pages' Sign-in page has them, on every install kind (docs/sign-in.md):

    signin [list [NAME]]                    the services people sign in with beside the server's own accounts: each one's state,
                                            where it signs people in and who may; one of them with its settings and sign-ins
    signin presets                          the services to choose from, what each is asked, the address to register there
    signin add PRESET [settings]            one tested, added and turned on (--off: left off; --only-test: nothing kept)
    signin change NAME [settings]           its settings, tested and kept; what is not named stays as it is
    signin test NAME [--login ID]           what a sign-in goes through, step by step; a directory's person looked up
    signin try NAME                         an address for one sign-in of your own, which signs nobody in here
    signin order NAME...                    the order people see them in and directories are asked in
    signin on NAME, off NAME, remove NAME
    signin link ACCOUNT NAME [--login ID]   an account linked to its person at a service
    signin unlink ACCOUNT NAME

The work is the server's own (tools/opendmtq_tools/signin/command.py, through db.py's runner: in this process on a host install
and the Windows bundle, in the tools container on Docker Compose), with the pages' words. A secret is never an argument, which a
list of processes shows: it comes from a file's first line, from standard input (-), or typed on a terminal.

Standard library only, Python 3.9 and later, as db.py.
"""

import datetime
import json
import os
import ssl
import sys

from . import db, env

# A certificate's or a key's file is at most this, as the pages take one.
PEM_MAX = 256 * 1024

# The services to choose from, in the page's order (tools/opendmtq_tools/signin/presets.py).
PRESETS = ("keycloak", "entra", "google", "authentik", "adfs", "okta", "oidc", "ad", "openldap", "freeipa", "389ds", "ldap")

# The settings a service is set to, by the owner's names for them (tools/opendmtq_tools/signin/owner.py): the option that says
# each, and its help. Those of one kind or preset alone say whose they are.
TEXTS = (
    ("name", "--name", "NAME", "its name on the sign-in pages"),
    ("address", "--address", "ADDRESS", "where it is: an address, or a directory's host (several with spaces between them)"),
    ("realm", "--realm", "REALM", "keycloak: the realm"),
    ("tenant", "--tenant", "ID", "entra: the directory (tenant) ID"),
    ("application", "--application", "SLUG", "authentik: the application's slug"),
    ("issuer", "--issuer", "ADDRESS", "oidc: the issuer, letter for letter"),
    ("client_id", "--client-id", "ID", "the client's ID there"),
    ("scopes", "--scopes", "SCOPES", "what its sign-in asks for, with spaces between them"),
    ("claim_login", "--claim-login", "CLAIM", "the claim a new account's ID is made of"),
    ("claim_groups", "--claim-groups", "CLAIM", "the claim that lists a person's groups"),
    ("bind_dn", "--bind-dn", "ACCOUNT", "a directory: the service account it is read with"),
    ("base", "--base", "PLACE", "a directory: where its people are"),
    ("filter", "--filter", "FILTER", "a directory: how a person is found, {login} in the typed ID's place"),
    ("groups_base", "--groups-base", "PLACE", "a directory: where its groups are"),
    ("groups_filter", "--groups-filter", "FILTER", "a directory: how the groups that name a person are found"),
    ("attr_id", "--attr-id", "ATTRIBUTE", "a directory: what never changes of a person"),
    ("attr_login", "--attr-login", "ATTRIBUTE", "a directory: a person's ID"),
    ("attr_name", "--attr-name", "ATTRIBUTE", "a directory: a person's name"),
    ("attr_mail", "--attr-mail", "ATTRIBUTE", "a directory: a person's e-mail address"),
)
# The secrets, from a file's first line.
SECRETS = (
    ("client_secret", "--client-secret-file", "the client's secret: a file whose first line it is, or - to type it"),
    ("bind_password", "--bind-password-file", "the service account's password: a file whose first line it is, or - to type it"),
    ("client_key_password", "--client-key-password-file", "the password of the client certificate's key: a file, or - to type it"),
)
# The certificates and the key, whole files whose text the server keeps.
PEMS = (
    ("ca", "--ca", "the certificate of the authority that signed its own ('' for none)"),
    ("client_cert", "--client-cert", "this server's own certificate for it ('' for none)"),
    ("client_key", "--client-key", "that certificate's key"),
)
# Where people sign in, and who may, by the words the options take.
DOORS = ("site", "launcher", "admin")
WHO = ("all", "groups", "domain", "linked")

# The option that sets each, for the words of one that cannot be kept.
OPTIONS = {**{name: option for name, option, _, _ in TEXTS}, **{name: option for name, option, _ in SECRETS + PEMS}, "doors": "--doors", "who": "--who",
           "groups": "--group", "domain": "--domain", "admin_groups": "--admin-group", "group_lookup": "--group-lookup", "tries": "--tries",
           "sign_out_there": "--sign-out-there", "links": "--links", "preset": "PRESET"}

# What a directory's and any other service's first steps ask besides where it is, for a terminal that can be asked.
ASKED = {"oidc": (("client_id", "Client ID"), ("client_secret", "Client secret")),
         "ldap": (("bind_dn", "Service account"), ("bind_password", "Its password"))}


class SignIn:
    """The commands (the module's docstring), the same words on every install: place is the install's (db.Place), runner where
    the steps run, has_https whether the server answers HTTPS, for where the server itself does not say."""

    def __init__(self, place, runner, has_https=lambda: False):
        self.place, self.runner, self.has_https = place, runner, has_https
        # This server's address, asked of it once (where()).
        self.at = None

    # -------------------------------------------------------------------------------------------- the steps

    def host(self):
        """This server's address as it is set, "" before the setup."""
        return os.environ.get("PUBLIC_HOST") or self.place.values().get("PUBLIC_HOST", "")

    def where(self):
        """How people reach this server, which the addresses to register and the one-time ones are made of: {"host", "https"}."""
        host = self.host()
        if not host:
            self.place.die(f"PUBLIC_HOST is not set: run {self.place.cli} setup first")
        return self.reached(host, running=True)

    def reached(self, host, running=False):
        """The same at an address; running: at the one it runs at, which is another than its settings' until its next start."""
        # The server says it itself while it runs; on a local network address nobody is sent to HTTPS.
        _, body = self.place.fetch("/opendmtq/health.php")
        try:
            said = dict(json.loads(body))
            host, https = running and said.get("host") or host, bool(said.get("https"))
        except (ValueError, TypeError):
            https = self.has_https()
        return {"host": host, "https": https and not env.is_lan_only(host)}

    def step(self, what, **args):
        """One step on the server's database: its answer, ok or not."""
        args["by"] = self.place.cli
        args["owner"] = os.environ.get("ADMIN_USER") or self.place.values().get("ADMIN_USER") or "admin"
        return self.runner.run("sign-in", self.place.environ(), what, self.at, args)

    def ask(self, what, **args):
        """The same, stopping with the words where it was not done."""
        if self.at is None:
            self.at = self.where()
        answer = self.step(what, **args)
        if not answer.get("ok"):
            self.refused(answer)
        return answer

    def refused(self, answer):
        """Stops with why a step was not done."""
        why = answer.get("why")
        if why == "bad_fields":
            self.place.die("\n".join([*self.wrong(answer), "Nothing was changed."]))
        if why == "links_asked":
            n = db.counted(answer["linked"], "account is", "accounts are")
            self.place.die(f"{n} linked to its people, and it may be another service now. --links keep: the same service at a new address, "
                           "they stay linked; --links drop: another service, the links go and the accounts stay. Nothing was changed.")
        if answer.get("says"):
            self.place.die(answer["says"] if answer["says"].endswith(".") else answer["says"] + ".")
        # The database's own reason.
        words = {"none": "the server has no database yet: start it once first",
                 "old_schema": f"the server has not started with this release yet: {self.place.start_words}"}.get(why)
        self.place.die(words or f"The database cannot be used: {db.why_words(why, answer.get('detail', ''), db.where_of(answer))}")

    # -------------------------------------------------------------------------------------------- beside other commands

    def moved(self, host):
        """What another address of the server asks of its services, said by the command that changed it: the new address to register
        at each one that knows the server by another. Nothing where there is none, or where the database cannot say it now."""
        self.at = self.reached(host)
        items = self.step("moved").get("items")
        if items:
            self.place.say("")
            self.place.warn("The redirect address of each sign-in service changes with it. Once the new one is registered there, people "
                            "can sign in with it again:")
            self.place.rows([row for one in items for row in ((one["name"], one["return_url"]), *([("", one["says"])] if one["says"] else []))])

    def attention(self):
        """The services that are on and sign nobody in as they stand: [(name, why and what there is to do)], [] where the database
        cannot say it now."""
        if not self.host():
            return []
        self.at = self.where()
        return [(one["name"], one["says"]) for one in self.step("attention").get("items") or []]

    # -------------------------------------------------------------------------------------------- what is typed

    def secret(self, path, prompt):
        """A secret from a file's first line; "-" is typed on a terminal, hidden, or read from what is piped in."""
        if path == "-":
            typed = db.ask_password(f"{prompt}: ")
            return sys.stdin.readline().rstrip("\r\n") if typed is None else typed
        first = db.read_secret(path)
        if first is None:
            self.place.die(f"cannot read {path}")
        # A service makes its client's secret, without a blank at either end; a password may have one.
        return first.strip() if prompt == "Client secret" else first

    def pem(self, path, what):
        """A certificate's or a key's file as its text; a certificate in the binary form Windows writes by itself too."""
        if not path:
            return ""
        try:
            with open(path, "rb") as f:
                data = f.read(PEM_MAX + 1)
        except OSError as e:
            self.place.die(f"cannot read {path} ({e.strerror or e})")
        if len(data) > PEM_MAX:
            self.place.die(f"{path} is larger than a certificate file can be ({PEM_MAX // 1024} KB)")
        if what != "client_key" and data[:1] == b"\x30":
            return ssl.DER_cert_to_PEM_cert(data)
        return data.decode("ascii", "replace")

    def given(self, args):
        """What the options say, in the owner's names; an option left out says nothing."""
        out = {name: getattr(args, name) for name, *_ in TEXTS if getattr(args, name) is not None}
        for name, option, _ in SECRETS:
            if getattr(args, name) is not None:
                out[name] = self.secret(getattr(args, name), {"client_secret": "Client secret", "bind_password": "Service account's password"}.get(name, "Key's password"))
        for name, _, _ in PEMS:
            if getattr(args, name) is not None:
                out[name] = self.pem(getattr(args, name), name)
        for name in ("who", "domain", "group_lookup", "tries"):
            if getattr(args, name) is not None:
                out[name] = getattr(args, name)
        if args.doors is not None:
            # With blanks or commas between them, as each is written elsewhere.
            out["doors"] = [door for part in args.doors for door in part.split(",") if door]
            for door in out["doors"]:
                if door not in DOORS:
                    self.place.die(f"--doors: {door} is none of {', '.join(DOORS)}")
        # Each group is an option of its own, as the place of one in a directory has commas; an empty one is none.
        for name in ("groups", "admin_groups"):
            if getattr(args, name) is not None:
                out[name] = [g for g in getattr(args, name) if g]
        if args.sign_out_there is not None:
            out["sign_out_there"] = args.sign_out_there == "yes"
        if getattr(args, "links", None):
            out["links"] = args.links
        return out

    def typed(self, prompt):
        """A line typed on a terminal, "" for none. Its end (Ctrl+D) ends the command, as Ctrl+C does."""
        try:
            return input(prompt).strip()
        except EOFError:
            self.place.say("")
            self.place.die("Nothing was changed.")

    @staticmethod
    def questions(given, preset):
        """What the options left out of a new service's first steps, for a terminal that can be asked: [(name, label, example)], an
        example of None for what is typed unseen."""
        if not (sys.stdin and sys.stdin.isatty()):
            return []
        # A preset's own questions, or its issuer whole in their place.
        first = [(one["name"], one["label"], one["example"]) for one in preset["asks"] if one["name"] not in given and "issuer" not in given]
        return first + [(name, label, None if name in ("client_secret", "bind_password") else "") for name, label in ASKED[preset["kind"]] if name not in given]

    def answered(self, questions, given):
        """given with an answer to each question; asked a second time, Enter keeps the one before."""
        for name, label, example in questions:
            if name == "bind_password" and not given.get("bind_dn"):
                continue
            before = given.get(name)
            if example is None:
                given[name] = db.ask_password(f"{label} (Enter: as before): " if before else f"{label}: ") or before or ""
            else:
                shown = f" [{before}]" if before else f" (such as {example})" if example else ""
                given[name] = self.typed(f"{label}{shown}: ") or before or ""
        return given

    def passed(self, given, questions, login):
        """A new service's test, until it passes: what was asked on the terminal is asked again after one that stops, anything else
        ends here."""
        while True:
            answer = self.step("try-new", given=given, login=login)
            if answer.get("ok"):
                self.steps(answer)
                if answer["passed"]:
                    return
                if not questions:
                    self.place.die("Nothing was added.")
            elif questions and answer.get("why") == "bad_fields" and {name for name, _ in answer["fields"]} & {name for name, _, _ in questions}:
                for line in self.wrong(answer):
                    self.place.warn(line)
            else:
                self.refused(answer)
            self.place.say("\nEnter keeps an answer as it is, and Ctrl+C ends this with nothing added.")
            self.answered(questions, given)

    @staticmethod
    def wrong(answer):
        """The fields that cannot be kept, each under its option."""
        lines = []
        for name, words in answer["fields"]:
            lines += [f"{OPTIONS.get(name, name)}: {words}", *(f"  {place}" for place in answer.get("places", {}).get(name, ()))]
        return lines

    # -------------------------------------------------------------------------------------------- what is shown

    @staticmethod
    def when(seconds):
        """A moment as this PC's clock has it."""
        return datetime.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")

    def service_rows(self, one, whole=False):
        """A service's lines; whole: with every setting that is said, and its last sign-ins."""
        role = {"on": "ok", "off": None, "unfinished": "warn", "secret": "warn", "address": "warn"}.get(one["state"], "bad")
        rows = [(one["name"], (one["state_words"], role) if role else one["state_words"]),
                ("Service", f"{one['service']}, {one['where']}" if one["where"] else one["service"])]
        if one["fail_says"] and one["state"] == "down":
            rows.append(("Since " + self.when(one["fail_at"]), one["fail_says"]))
        rows += [("Where it signs in", ", ".join(one["door_words"]) or "Nowhere"), ("Who can sign in", one["who_words"]), *(("", place) for place in one["who_places"]),
                 ("Admin rights", one["admin_words"]), *(("", place) for place in one["admin_places"])]
        if one["return_url"]:
            # With another address than the one registered there, nobody comes back from it.
            rows.append(("New redirect address" if one["state"] == "address" else "Redirect address", one["return_url"]))
        rows.append(("Linked accounts", str(one["linked"])))
        if not whole:
            return rows + [("Last sign-in", self.when(one["ok_at"]) if one["ok_at"] else "None yet")]
        people = ("who", "groups", "domain", "admin_groups", "address", "realm", "tenant", "application", "issuer")
        for name, value in one["settings"].items():
            if name in people or value in ("", None, False):
                continue
            # A kept certificate is its text: that there is one, not its lines.
            value = "yes" if value is True else "kept" if "-----BEGIN" in str(value) else str(value)
            rows.append((OPTIONS.get(name, name), value))
        rows += [(OPTIONS.get(name, name).replace("-file", ""), {"set": "kept", "unreadable": "came with a backup and cannot be used on this server: to be entered again"}[state])
                 for name, state in one["secrets"].items() if state != "none"]
        for e in one["signins"]:
            came = e["came"] + (f": {e['says']}" if e["says"] else "")
            rows.append((self.when(e["at"]), ", ".join(x for x in (e["who"], e["door_words"], came) if x)))
        return rows

    def steps(self, answer):
        """A test's steps, as far as it went, and the person it looked up."""
        for one in answer["steps"]:
            if one["state"] == "skip":
                continue
            if one["state"] == "bad":
                # Why it stopped there, and what makes it pass.
                self.place.warn(f"{one['label']}: {one['note']}" + (f". {one['fix']}" if one["fix"] else ""))
            else:
                self.place.ok(f"{one['label']}" + (f": {one['note']}" if one["note"] else ""))
        person = answer["person"]
        if person:
            name = f" ({person['name']})" if person["name"] and person["name"] != person["login"] else ""
            self.place.ok(f"{person['login']}{name}: " + (", ".join(person["groups"]) or "in no group"))

    def register(self, preset):
        """The address to register at a service before its people can come back from it."""
        if preset["return_url"]:
            self.place.rows([("Redirect address", preset["return_url"])])
            self.place.say("  " + preset["register"])
            if preset["fit_says"]:
                self.place.warn(preset["fit_says"])

    # -------------------------------------------------------------------------------------------- the commands

    def list(self, name=None):
        """signin: every service; with a name one of them, whole."""
        items = self.ask("list")["items"]
        if name is not None:
            items = [one for one in items if name in (one["id"], one["name"]) or one["name"].casefold() == name.casefold()]
            if not items:
                self.place.die(f"There is no sign-in service named {name}.")
        elif not items:
            self.place.say("People sign in with this server's accounts alone.")
        for i, one in enumerate(items):
            if i:
                self.place.say("")
            self.place.rows(self.service_rows(one, name is not None))
        return 0

    def presets(self):
        """signin presets: the services to choose from."""
        for i, one in enumerate(self.ask("presets")["items"]):
            if i:
                self.place.say("")
            rows = [(one["preset"], one["name"])]
            asks = ", ".join(OPTIONS[f["name"]] for f in one["asks"])
            if asks:
                rows.append(("Asks", asks))
            if one["return_url"]:
                rows += [("Redirect address", one["return_url"]), ("", one["register"])]
            if one["fit_says"]:
                rows.append(("", one["fit_says"]))
            self.place.rows(rows)
        return 0

    def add(self, args):
        """signin add: tested first, then kept and turned on."""
        items = self.ask("presets")["items"]
        preset = next(one for one in items if one["preset"] == args.preset)
        self.register(preset)
        given = {"preset": args.preset, **self.given(args)}
        questions = self.questions(given, preset)
        self.answered(questions, given)
        if not args.no_test:
            self.passed(given, questions, args.login or "")
        if args.only_test:
            return 0
        done = self.ask("add", given={**given, "on": not args.off})
        self.place.ok(done["says"])
        if done["service"]["kind"] == "oidc":
            # Whether it takes the redirect address and what it says of a person shows at a first sign-in alone.
            self.place.say(f"{self.place.cli} signin try \"{done['service']['name']}\" makes an address for a sign-in of your own.")
        return 0

    def change(self, args):
        """signin change: tested with the changes first where they say how it is reached, then kept."""
        given = self.given(args)
        if not given:
            self.place.die(f"{self.place.cli} signin change --help lists what can be changed.")
        people = {"who", "groups", "domain", "admin_groups", "doors", "name"}
        if not set(given) <= people and not args.no_test:
            answer = self.ask("test", service=args.service, given={k: v for k, v in given.items() if k != "links"}, login=args.login or "")
            self.steps(answer)
            if not answer["passed"]:
                self.place.die("Nothing was changed.")
        if args.only_test:
            return 0
        self.place.ok(self.ask("change", service=args.service, given=given)["says"])
        return 0

    def test(self, service, login=None):
        """signin test: the service as it is."""
        answer = self.ask("test", service=service, login=login or "")
        self.steps(answer)
        if not answer["passed"]:
            return 1
        self.place.ok(f"{answer['name']} answers, and every step passed.")
        return 0

    def trial(self, service):
        """signin try: an address for one sign-in, whose end says who it is there and what they are here."""
        made = self.ask("trial", service=service)
        self.place.rows([("Open once", made["url"]), ("Until", self.when(made["expires"]))])
        return 0

    def turn(self, service, on):
        """signin on, signin off."""
        self.place.ok(self.ask("turn", service=service, on=on)["says"])
        return 0

    def order(self, services):
        """signin order."""
        items = self.ask("order", services=services)["items"]
        self.place.rows([(str(i), one["name"]) for i, one in enumerate(items, 1)])
        return 0

    def remove(self, service, yes=False):
        """signin remove: asked first, with how many accounts are linked to it."""
        there = self.ask("remove", service=service, look=True)
        if not yes:
            linked = (f" {db.counted(there['linked'], 'account is', 'accounts are')} linked to it and will stay, without the link."
                      if there["linked"] else "")
            if not (sys.stdin and sys.stdin.isatty()):
                self.place.die(f"{there['name']}:{linked or ' nobody is linked to it.'} --yes removes it without this question")
            if self.typed(f"Remove {there['name']}?{linked} [y/N] ").lower() not in ("y", "yes"):
                self.place.say("Nothing was changed.")
                return 1
        self.place.ok(self.ask("remove", service=service)["says"])
        return 0

    def link(self, account, service, login=None):
        """signin link: a directory's person at once, elsewhere a one-time address for them."""
        made = self.ask("link", account=account, service=service, login=login or "")
        if "person" in made:
            self.place.ok(made["says"])
            return 0
        # Only the person can say who they are there.
        self.place.rows([(f"For {made['account']}", made["url"]), ("Opens once, until", self.when(made["expires"]))])
        return 0

    def unlink(self, account, service):
        """signin unlink."""
        self.place.ok(self.ask("unlink", account=account, service=service)["says"])
        return 0


# ------------------------------------------------------------------------------------------------ the command line

def add_settings(p):
    """The options that say a service's settings, on add and on change."""
    for name, option, meta, words in TEXTS:
        p.add_argument(option, dest=name, metavar=meta, help=words)
    for name, option, words in SECRETS:
        p.add_argument(option, dest=name, metavar="FILE", help=words)
    for name, option, words in PEMS:
        p.add_argument(option, dest=name, metavar="FILE", help=words)
    p.add_argument("--group-lookup", choices=["auto", "chain", "memberof", "search"], help="a directory: how a person's groups are found")
    p.add_argument("--tries", type=int, metavar="N", help="a directory: after how many wrong passwords of one person in 30 minutes it is not asked "
                   "for them (1 to 20; 4 unless set, 2 for 389 Directory Server)")
    p.add_argument("--sign-out-there", choices=["yes", "no"], help="whether signing out here signs out there too")
    p.add_argument("--doors", nargs="+", metavar="DOOR", help="where it signs people in: site (the players' site), launcher (the PC client), admin "
                   "(the admin pages)")
    p.add_argument("--who", choices=WHO, help="who may sign in: everyone there, some groups, one Google Workspace domain, linked accounts")
    p.add_argument("--group", dest="groups", action="append", metavar="GROUP", help="with groups: one of them (again for another)")
    p.add_argument("--domain", metavar="DOMAIN", help="with domain: which one")
    p.add_argument("--admin-group", dest="admin_groups", action="append", metavar="GROUP",
                   help="a group that gets admin rights (again for another; '' for none)")
    p.add_argument("--login", metavar="ID", help="a directory: one person's ID there, to look up in the test")
    p.add_argument("--no-test", action="store_true", help="keep it without testing it")
    p.add_argument("--only-test", action="store_true", help="test it and keep nothing")


def add_commands(sub, run):
    """signin on an argparse sub-parser list; run(name, args) runs one (each command line gives its own, with its place and
    runner)."""
    p = sub.add_parser("signin", help="the sign-in services: Keycloak, Microsoft Entra ID, Google, Active Directory and others, beside "
                                      "the server's own accounts")
    ssub = p.add_subparsers(dest="signin_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("list", a), service=None)
    one = ssub.add_parser("list", help="every service and its state; one of them with its settings and last sign-ins")
    one.add_argument("service", nargs="?", metavar="NAME")
    one.set_defaults(fn=lambda a: run("list", a))
    ssub.add_parser("presets", help="the services to choose from, and the address to register at each").set_defaults(fn=lambda a: run("presets", a))
    one = ssub.add_parser("add", help="test a service, add it and turn it on")
    one.add_argument("preset", metavar="PRESET", choices=PRESETS, help=", ".join(PRESETS) + " (oidc: any other with OpenID Connect; ldap: "
                                                                                          "any other directory)")
    one.add_argument("--off", action="store_true", help="add it without turning it on")
    add_settings(one)
    one.set_defaults(fn=lambda a: run("add", a))
    one = ssub.add_parser("change", help="change a service's settings; what is not named stays as it is")
    one.add_argument("service", metavar="NAME")
    add_settings(one)
    one.add_argument("--links", choices=["keep", "drop"], help="where it may be another service now: whether the accounts linked to its "
                                                             "people stay linked")
    one.set_defaults(fn=lambda a: run("change", a))
    for name, words in (("test", "what a sign-in with it goes through, step by step"), ("try", "an address for one sign-in of your own"),
                        ("on", "turn it on"), ("off", "turn it off"), ("remove", "remove it; the accounts stay")):
        one = ssub.add_parser(name, help=words)
        one.add_argument("service", metavar="NAME")
        if name == "test":
            one.add_argument("--login", metavar="ID", help="a directory: one person's ID there, to look up")
        if name == "remove":
            one.add_argument("--yes", action="store_true", help="do not ask")
        one.set_defaults(fn=lambda a, name=name: run(name, a))
    one = ssub.add_parser("order", help="the order people see them in and directories are asked in")
    one.add_argument("services", nargs="+", metavar="NAME")
    one.set_defaults(fn=lambda a: run("order", a))
    one = ssub.add_parser("link", help="link an account to its person at a service")
    one.add_argument("account", metavar="ACCOUNT", help="the account's ID on this server")
    one.add_argument("service", metavar="NAME")
    one.add_argument("--login", metavar="ID", help="a directory: the person's ID there")
    one.set_defaults(fn=lambda a: run("link", a))
    one = ssub.add_parser("unlink", help="take an account's link to a service away")
    one.add_argument("account", metavar="ACCOUNT", help="the account's ID on this server")
    one.add_argument("service", metavar="NAME")
    one.set_defaults(fn=lambda a: run("unlink", a))


def dispatch(commands, name, args):
    """Runs the command name (add_commands' names) on a SignIn; its exit status."""
    table = {
        "list": lambda: commands.list(args.service),
        "presets": lambda: commands.presets(),
        "add": lambda: commands.add(args),
        "change": lambda: commands.change(args),
        "test": lambda: commands.test(args.service, args.login),
        "try": lambda: commands.trial(args.service),
        "on": lambda: commands.turn(args.service, True),
        "off": lambda: commands.turn(args.service, False),
        "remove": lambda: commands.remove(args.service, args.yes),
        "order": lambda: commands.order(args.services),
        "link": lambda: commands.link(args.account, args.service, args.login),
        "unlink": lambda: commands.unlink(args.account, args.service),
    }
    return table[name]()
