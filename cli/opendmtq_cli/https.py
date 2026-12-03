"""The server's HTTPS certificate, from a terminal, as the admin pages' HTTPS group shows it
(tools/opendmtq_tools/admin/https_card.py):

    https                                   the certificate the server answers HTTPS with: its own authority's, which up
                                            makes and renews, or the owner's; its subject, issuer, names, SHA-256
                                            fingerprint and end, and what /ca.crt hands out
    https check CHAIN KEY [--ca AUTHORITY]  whether the server's HTTPS can take a certificate of the owner's (nothing kept)
    https use CHAIN KEY [--ca AUTHORITY]    the owner's certificate checked, then answered with (the edge starts again)
    https own                               the server's own certificate again

CHAIN is the certificate, then the authorities between it and the root, in one PEM file; KEY its private key, without a
password (the edge starts with nobody to type one); AUTHORITY the owner's own authority, for a chain that ends at one of
theirs (a chain from a public authority ends at one the system trusts).

Their API twins are GET /server/https and POST /server/https/check; use and own are the command line's alone (the pages
name them): they start the edge again, which only the server PC's command line does.

The files are the edge's (data/https). serve/owner holds the owner's (server.crt, server.key, and ca.crt for an authority
of theirs) with the mark the server's check writes when it passes them (owner.ok, the SHA-256 of exactly those files, and
owner.json, what the certificate is): the edge answers with them only as marked (server/edge/start.sh), else with
serve/server.crt, the server's own (tools/opendmtq_tools/tls.py). public/ is where the edge says what it answers with:
edge-owner (the check's description of the owner's) and owner-ca.crt (what /ca.crt hands out then), or edge-plain (no
HTTPS at all). The check is the server's own, server/edge/check.php: the key the certificate's, the chain whole and ending
at the owner's authority or one the system trusts, the names covering the server's address, every date good. The command
line runs it before the edge takes a certificate, and again at each up.

A host install and the Windows bundle answer on plain HTTP alone, and their program says so
(host/opendmtq_host/certificate.py). Standard library only, Python 3.9 and later, as db.py.
"""

import json
import os
import re
import shutil
import time

from . import db, env

# The largest file a certificate, a chain or a key comes in, as the pages take one (admin/settings.py PEM_MAX).
PEM_MAX = 256 * 1024
# The owner's certificate's end is said this many days ahead, as the Status page does and as doctor says the server's own.
ENDING_DAYS = 30
# The files of an owner's certificate in its folder, as the edge reads them, by the check's names for them.
FILES = (("cert", "server.crt"), ("key", "server.key"), ("ca", "ca.crt"))
# Beside the owner's folder: the new one while it is checked, and the one before while the edge takes the new one.
NEW = ".owner-new"
OLD = ".owner-old"


# ------------------------------------------------------------------------------------------------ where things are

def https_dir(data):
    """data/https: the server's own authority, the edge's files (serve) and what it says (public)."""
    return os.path.join(data, "https")


def owner_dir(data):
    """data/https/serve/owner: the owner's certificate, as the edge reads it."""
    return os.path.join(https_dir(data), "serve", "owner")


def public_dir(data):
    """data/https/public: what the edge says it answers with, and what /ca.crt hands out."""
    return os.path.join(https_dir(data), "public")


def has_owner_files(folder):
    """True when a folder holds an owner's certificate and its key (what the edge looks for)."""
    return all(os.path.isfile(os.path.join(folder, name)) for name in ("server.crt", "server.key"))


def read_json(path):
    """A JSON object from a file, or None when it is not there or not one."""
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def edge_owner(data):
    """The owner's certificate the edge answers with, as its last start said (public/edge-owner: the check's description
    of it), or None while it answers with the server's own or none."""
    found = read_json(os.path.join(public_dir(data), "edge-owner"))
    # Only a description the check passed: anything else is no certificate of the owner's in use.
    return found if found and found.get("ok") is True else None


# ------------------------------------------------------------------------------------------------ words

def plain_name(name):
    """A certificate's name as a person reads it: play.example.org for check.php's DNS:play.example.org, 192.168.1.10 for
    its IP Address:192.168.1.10."""
    kind, _, value = name.partition(":")
    return value.strip() if kind in ("DNS", "IP Address") and value else name


def day(seconds):
    """A Unix time as the day it falls on (UTC), as the pages say an end."""
    return time.strftime("%Y-%m-%d", time.gmtime(seconds))


def described(answer):
    """check.php's description of a certificate (its answer, or the edge's edge-owner) in the form db.certificate()
    reads one: subject, issuer, names, fingerprint, the end as a day and as a Unix time, whether it ended."""
    ends = answer.get("ends")
    out = {"subject": answer.get("subject") or "", "issuer": answer.get("issuer") or "",
           "names": [plain_name(n) for n in answer.get("names") or []], "fingerprint": answer.get("fingerprint") or ""}
    if isinstance(ends, (int, float)):
        out.update(ends=day(ends), ends_at=ends, ended=ends <= time.time())
    return out


def checked_words(answer):
    """A passing check in a sentence (the pages' https.checked): what the certificate is."""
    c = described(answer)
    return (f"This certificate can be used: {c['subject']}, issued by {c['issuer']}, for {', '.join(c['names'])}, valid "
            f"until {c.get('ends', '?')}, SHA-256 {c['fingerprint']}.")


def refusal_words(answer, given, host):
    """Why check.php refused a certificate, in words naming the files as the owner gave them (given: cert, key, ca)."""
    why = answer.get("why")
    detail = str(answer.get("detail") or "")
    chain, key, ca = given.get("cert"), given.get("key"), given.get("ca")
    if why == "not_certificate":
        # The detail names the file it found none in: the authority's (ca.crt beside the others) or the chain's.
        return f"{ca if ca and 'ca.crt' in detail else chain} holds no certificate"
    if why == "no_key":
        return f"{key} holds no private key"
    if why == "key_encrypted":
        return f"the key in {key} is encrypted, and the server's HTTPS takes a key without a password"
    if why == "key_mismatch":
        return f"{key} is not the key of the certificate in {chain}"
    if why == "not_yet":
        # The detail says which one and when: "the certificate begins at 2026-12-01 00:00 UTC".
        return f"it is not valid yet: {detail}"
    if why == "expired":
        return f"it has ended: {detail}"
    if why == "names":
        # "the certificate names DNS:a, IP Address:b, not host": its names as a person reads them.
        m = re.match(r"the certificate names (.*), not ", detail)
        names = [plain_name(n.strip()) for n in m.group(1).split(",")] if m and m.group(1) != "no address" else []
        named = f" (it names {', '.join(names)})" if names else " (it names no address)"
        # The address without its port, as the names are held to it (an IPv6 address may come in brackets).
        bare = re.sub(r":\d+$", "", host or "").strip("[]")
        return f"its names do not cover the server's address, {bare}{named}"
    if why == "chain":
        if "did not sign" in detail:
            # A certificate between missing or out of order: the check's own words say which.
            return f"the chain in {chain} is not whole: {detail}"
        if ca:
            return f"the chain in {chain} does not end at the authority in {ca}"
        return (f"the chain in {chain} does not end at an authority the server trusts (an authority of the owner's is "
                "given with --ca)")
    if why == "no_openssl":
        return "the server's PHP has no openssl extension"
    if why == "mark":
        return f"the checked files could not be marked for the edge ({detail})"
    return f"the check answered: {detail or 'nothing'}"


def answer_of(output, code, inside="", here=""):
    """check.php's answer from what it printed: its last line that is a JSON object with ok, its paths inside the
    container (inside) named as this PC has them (here); a check that printed none is said by its last words."""
    for line in reversed((output or "").splitlines()):
        try:
            found = json.loads(line)
        except ValueError:
            # Anything else (a warning, compose's own words) is passed over.
            continue
        if isinstance(found, dict) and "ok" in found:
            if inside and isinstance(found.get("detail"), str):
                found["detail"] = found["detail"].replace(inside, here)
            return found
    return {"ok": False, "why": "other", "detail": db.last_words(output) or f"exit {code}"}


def edge_words(log):
    """Why the edge did not take a certificate, from its log: nginx's own refusal ([emerg]), else the edge's last line."""
    lines = [line.strip() for line in (log or "").splitlines() if line.strip()]
    refused = [line.split("[emerg]", 1)[1].strip(" :") for line in lines if "[emerg]" in line]
    if refused:
        return refused[-1]
    said = [line for line in lines if line.startswith("edge:")]
    return said[-1][len("edge:"):].strip() if said else ""


# ------------------------------------------------------------------------------------------------ the server's HTTPS

def state_of(data):
    """The server's HTTPS as GET /server/https gives it, from the edge's files: {"state": owner | own | plain | none,
    "certificate" (the one the edge answers with, as db.certificate() describes one), "authority": owner | public | own
    | None, "authority_certificate" (what /ca.crt hands out, described)}."""
    owner = edge_owner(data)
    public = public_dir(data)
    if owner is not None:
        authority = "owner" if owner.get("authority") == "owner" else "public"
        # /ca.crt hands out the owner's authority as the edge copied it (owner-ca.crt), or nothing for a public one.
        given = db.certificate(os.path.join(public, "owner-ca.crt")) if authority == "owner" else None
        return {"state": "owner", "certificate": described(owner), "authority": authority, "authority_certificate": given}
    # The edge runs on plain HTTP alone (its start found no certificate it could use).
    if os.path.exists(os.path.join(public, "edge-plain")):
        return {"state": "plain", "certificate": None, "authority": None, "authority_certificate": None}
    ca = os.path.join(https_dir(data), "ca.crt")
    if not os.path.isfile(ca):
        # Before the first up: nothing made yet.
        return {"state": "none", "certificate": None, "authority": None, "authority_certificate": None}
    return {"state": "own", "certificate": db.certificate(os.path.join(https_dir(data), "serve", "server.crt")),
            "authority": "own", "authority_certificate": db.certificate(ca)}


def ending(certificate):
    """Days until a certificate's end when it falls within ENDING_DAYS (0 or less: ended), else None."""
    ends = (certificate or {}).get("ends_at")
    if ends is None:
        return None
    days = (ends - time.time()) / 86400
    return days if days < ENDING_DAYS else None


def owner_door_lines(data, address, cli="./opendmtq"):
    """What up and doctor say of the HTTPS door at address once it answers with the owner's certificate: [(kind, line)],
    kind ok or warn: what the certificate is, what /ca.crt hands out, and its end within 30 days (its renewal is the
    owner's). None while the edge answers with the server's own (the callers' own lines say that one)."""
    s = state_of(data)
    if s["state"] != "owner":
        return None
    c = s["certificate"]
    lines = [("ok", f"HTTPS on the same port: {address} (the owner's certificate: {c['subject']}, valid until "
                    f"{c.get('ends', '?')})")]
    if s["authority"] == "owner":
        # The fingerprint a phone compares before it trusts what /ca.crt hands it.
        given = s["authority_certificate"] or {}
        lines.append(("ok", f"  /ca.crt hands out the owner's authority; its SHA-256 fingerprint: "
                            f"{given.get('fingerprint', '?')}"))
    else:
        lines.append(("ok", "  /ca.crt hands out nothing: a public authority signed it"))
    days = ending(c)
    if days is not None:
        when = f"ended on {c['ends']}" if days <= 0 else f"ends on {c['ends']}, in {max(int(days), 1)} days"
        lines.append(("warn", f"the owner's certificate the server answers HTTPS with {when}: {cli} https use takes "
                              "the new one"))
    return lines


# ------------------------------------------------------------------------------------------------ the install

class Place:
    """Where an install's HTTPS is and how its edge starts again: Docker Compose's (cli/opendmtq_cli/app.py
    ComposeHttps), or none at all (a host install's and the Windows bundle's, which answer on plain HTTP alone)."""

    # The command people type, for the lines that name one.
    cli = "./opendmtq"
    # Whether this install answers HTTPS at all (Docker Compose's edge does).
    has_https = True

    def data(self):
        """The data folder on this PC."""
        raise NotImplementedError

    def address(self):
        """The address phones use (PUBLIC_HOST): what the certificate's names must cover."""
        raise NotImplementedError

    def prepare(self):
        """What the check needs, made ready (Docker Compose: the server's image, whose PHP runs it)."""

    def check(self, folder, host, mark=False):
        """server/edge/check.php's answer (a dict) on the files in folder (server.crt, server.key, ca.crt where there),
        held to host; mark: owner.ok and owner.json written there when it passes, both removed when it does not."""
        raise NotImplementedError

    def running(self):
        """True while the edge runs (it reads the certificate at its start)."""
        raise NotImplementedError

    def restart_edge(self):
        """The edge started again, waited for until the server answers through it."""
        raise NotImplementedError

    def edge_said(self):
        """Why the edge did not take a certificate, from its log ("" when it says nothing)."""
        return ""

    def ensure_own(self):
        """The server's own certificate made where it is missing or about to end (up's step)."""

    def hand_over(self, path):
        """A file or folder made here handed to the user the edge and the check run as (Docker Compose run as root:
        the containers' www-data), so that they can read the key."""

    # The terminal's lines: each command line gives its own.
    def ok(self, msg):
        print(msg)

    def warn(self, msg):
        print(msg)

    def say(self, msg=""):
        print(msg)

    def rows(self, pairs):
        for label, value in pairs:
            print(f"{label}: {value[0] if isinstance(value, tuple) else value}")

    def die(self, msg):
        raise SystemExit(msg)


# The words for an install without HTTPS: the pages' https.state_host.
PLAIN_ONLY = "This install answers on plain HTTP alone"


class Https:
    """The commands (the module's docstring), the same words on every install."""

    def __init__(self, place):
        self.place = place

    # -------------------------------------------------------------------------------------------- helpers

    def with_https(self):
        """Stops on an install without HTTPS: nothing there takes a certificate."""
        if not self.place.has_https:
            self.place.die(f"{PLAIN_ONLY}: it has no HTTPS door for a certificate.")

    def host(self):
        """The address the certificate's names must cover; stops before the first setup."""
        host = self.place.address()
        if not host:
            self.place.die(env.not_set_up(self.place.cli))
        return host

    def read_given(self, path, what):
        """A file the owner gave, as bytes; stops on one that cannot be read or is larger than a certificate's file."""
        try:
            if os.path.getsize(path) > PEM_MAX:
                self.place.die(f"{path} is larger than a certificate file can be ({PEM_MAX // 1024} KB)")
            with open(path, "rb") as f:
                return f.read()
        except OSError as e:
            self.place.die(f"cannot read {what} {path} ({e.strerror or e})")

    def stage(self, chain, key, ca=None):
        """The owner's files copied into a folder of their own beside the edge's (data/https/serve/.owner-new): the
        check runs on these copies and the edge reads the same bytes. Its key the data owner's alone (0600), as the
        server's own key is."""
        given = [(self.read_given(chain, "the certificate chain"), "server.crt", 0o644),
                 (self.read_given(key, "the key"), "server.key", 0o600)]
        if ca:
            given.append((self.read_given(ca, "the authority"), "ca.crt", 0o644))
        folder = os.path.join(https_dir(self.place.data()), "serve", NEW)
        # One left by a run that stopped half-way goes first.
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder, mode=0o700)
        # makedirs' mode is masked by the umask: the folder holds a key.
        os.chmod(folder, 0o700)
        self.place.hand_over(folder)
        for data, name, mode in given:
            path = os.path.join(folder, name)
            # Created with its mode, never readable by others for a moment.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(path, mode)
            self.place.hand_over(path)
        return folder

    def checked(self, chain, key, ca, mark):
        """The owner's files staged and checked: (their folder, the check's answer). Stops, the copies gone, when the check
        refuses them."""
        host = self.host()
        self.place.prepare()
        folder = self.stage(chain, key, ca)
        try:
            answer = self.place.check(folder, host, mark=mark)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        if not answer.get("ok"):
            shutil.rmtree(folder, ignore_errors=True)
            words = refusal_words(answer, {"cert": chain, "key": key, "ca": ca}, host)
            self.place.die(f"This certificate cannot be used: {words}." + (" Nothing changed: HTTPS answers as before."
                                                                          if mark else ""))
        return folder, answer

    def authority_words(self, state):
        """What /ca.crt hands out, in words: the owner's or the server's own authority with its fingerprint, or nothing."""
        given = state.get("authority_certificate") or {}
        if state.get("authority") == "public":
            return "Nothing: a public authority signed it"
        whose = "The owner's authority" if state.get("authority") == "owner" else "This server's own authority"
        parts = [given.get("subject"), f"SHA-256 {given['fingerprint']}" if given.get("fingerprint") else None,
                 f"valid until {given['ends']}" if given.get("ends") else None]
        return f"{whose}: " + ", ".join(p for p in parts if p)

    # -------------------------------------------------------------------------------------------- the commands

    def show(self):
        """./opendmtq https: the certificate the server answers HTTPS with, as the HTTPS group shows it."""
        if not self.place.has_https:
            self.place.rows([("HTTPS", PLAIN_ONLY)])
            return 0
        data = self.place.data()
        s = state_of(data)
        c = s["certificate"] or {}
        if s["state"] == "owner":
            days = ending(c)
            state = (("On, with the owner's certificate", "ok") if days is None else
                     (f"On, with the owner's certificate, which ended on {c['ends']}", "bad") if days <= 0 else
                     (f"On, with the owner's certificate, which ends on {c['ends']}", "warn"))
        elif s["state"] == "own":
            state = ("On, with this server's own certificate authority", "ok")
        elif s["state"] == "plain":
            state = (f"Off: the server answers on plain HTTP alone ({self.place.cli} logs edge says why)", "warn")
        else:
            state = (f"Off: no certificate yet ({self.place.cli} up makes the server's own)", "warn")
        rows = [("HTTPS", state)]
        if c.get("problem"):
            rows.append(("Certificate", (c["problem"], "bad")))
        elif c:
            rows.append(("Certificate", c.get("subject") or ""))
            # The issuer where it is another (a certificate of its own authority's has the one subject).
            if c.get("issuer") and c.get("issuer") != c.get("subject"):
                rows.append(("Issued by", c["issuer"]))
            if c.get("names"):
                rows.append(("Names", ", ".join(c["names"])))
            rows.append(("Fingerprint", f"SHA-256 {c.get('fingerprint', '')}"))
            if c.get("ends"):
                rows.append(("Valid until", (c["ends"], "bad") if c.get("ended") else c["ends"]))
        if s["authority"]:
            rows.append(("/ca.crt hands out", self.authority_words(s)))
        owner = owner_dir(data)
        if s["state"] != "owner" and has_owner_files(owner):
            # The owner's files there, and the edge answering with others: why, by the same check the edge goes by.
            rows.append(("Owner's certificate", self.waiting_words(owner)))
        self.place.rows(rows)
        return 0

    def waiting_words(self, owner):
        """The owner's certificate in its folder that the edge does not answer with, and why (its check, run again)."""
        host = self.place.address()
        if not host:
            return f"{owner}, not in use"
        self.place.prepare()
        answer = self.place.check(owner, host)
        given = {"cert": os.path.join(owner, "server.crt"), "key": os.path.join(owner, "server.key"),
                 "ca": os.path.join(owner, "ca.crt") if os.path.isfile(os.path.join(owner, "ca.crt")) else None}
        if not answer.get("ok"):
            return (f"{owner}, not in use: {refusal_words(answer, given, host)}", "bad")
        return (f"{owner}, not in use: it passes its check, and the edge answers with it from its next start "
                f"({self.place.cli} up)", "warn")

    def check(self, chain, key, ca=None):
        """./opendmtq https check CHAIN KEY [--ca AUTHORITY]: whether the server's HTTPS can take it; nothing kept."""
        self.with_https()
        folder, answer = self.checked(chain, key, ca, mark=False)
        # The copies were the check's alone.
        shutil.rmtree(folder, ignore_errors=True)
        self.place.ok(checked_words(answer))
        return 0

    def use(self, chain, key, ca=None):
        """./opendmtq https use CHAIN KEY [--ca AUTHORITY]: checked, put in the edge's folder as checked, and answered with
        once the edge starts again; when the edge does not take it, what was there before is put back."""
        self.with_https()
        data = self.place.data()
        owner = owner_dir(data)
        old = os.path.join(os.path.dirname(owner), OLD)
        # The folder of a run that stopped half-way goes first.
        shutil.rmtree(old, ignore_errors=True)
        folder, answer = self.checked(chain, key, ca, mark=True)
        self.place.ok(checked_words(answer))
        # The one before set aside until the edge takes the new one; the new one in its place, its mark with it.
        had = os.path.isdir(owner)
        if had:
            os.rename(owner, old)
        os.rename(folder, owner)
        if not self.place.running():
            shutil.rmtree(old, ignore_errors=True)
            self.place.ok(f"In place: the server answers HTTPS with it from its next start ({self.place.cli} up).")
            return 0
        self.place.say("Starting the edge again with it")
        self.place.restart_edge()
        # The edge says what it answers with at its start (edge-owner): this certificate, or the server's own.
        said = edge_owner(data)
        if said is not None and said.get("fingerprint") == answer.get("fingerprint"):
            shutil.rmtree(old, ignore_errors=True)
            given = ("the owner's authority" if answer.get("authority") == "owner"
                     else "nothing: a public authority signed it")
            self.place.ok(f"HTTPS answers with the owner's certificate now; /ca.crt hands out {given}.")
            return 0
        # The edge did not take it (nginx refused what the check passed): what was there before, again.
        why = self.place.edge_said()
        shutil.rmtree(owner, ignore_errors=True)
        if had:
            os.rename(old, owner)
        self.place.restart_edge()
        self.place.die(f"The edge did not take it{': ' + why if why else ''}. Nothing changed: HTTPS answers as before.")

    def own(self):
        """./opendmtq https own: the owner's certificate taken out, the server's own answered with again."""
        self.with_https()
        data = self.place.data()
        owner = owner_dir(data)
        if not os.path.isdir(owner) and edge_owner(data) is None:
            self.place.ok("HTTPS answers with the server's own certificate already.")
            return 0
        # The server's own made first where it is missing or about to end, as up makes it.
        self.place.ensure_own()
        old = os.path.join(os.path.dirname(owner), OLD)
        shutil.rmtree(old, ignore_errors=True)
        if os.path.isdir(owner):
            os.rename(owner, old)
        if not self.place.running():
            shutil.rmtree(old, ignore_errors=True)
            self.place.ok(f"The server answers HTTPS with its own certificate from its next start ({self.place.cli} up).")
            return 0
        self.place.say("Starting the edge again with the server's own certificate")
        self.place.restart_edge()
        # The owner's key is gone with its folder once the edge holds none of it.
        shutil.rmtree(old, ignore_errors=True)
        s = state_of(data)
        if s["state"] != "own":
            self.place.die(f"The edge has no certificate it can use: it answers on plain HTTP alone "
                           f"({self.place.cli} logs edge says why)")
        # The fingerprint phones compare before they trust /ca.crt again.
        given = s["authority_certificate"] or {}
        self.place.ok(f"HTTPS answers with the server's own certificate again; /ca.crt hands out its authority, SHA-256 "
                      f"{given.get('fingerprint', '?')}.")
        return 0

    def recheck(self):
        """Before the edge starts (up, restart, repair): the owner's certificate held to its check again, its mark written
        anew or removed, so that one that ended, or changed since, is never answered with. True when a running edge must
        start again to answer with what it should now."""
        if not self.place.has_https:
            return False
        data = self.place.data()
        owner = owner_dir(data)
        said = edge_owner(data)
        if not has_owner_files(owner):
            # Nothing of the owner's there: an edge that still answers with it goes back to the server's own.
            return said is not None
        host = self.place.address()
        answer = self.place.check(owner, host, mark=True)
        if not answer.get("ok"):
            given = {"cert": os.path.join(owner, "server.crt"), "key": os.path.join(owner, "server.key"),
                     "ca": os.path.join(owner, "ca.crt") if os.path.isfile(os.path.join(owner, "ca.crt")) else None}
            self.place.warn(f"the owner's certificate in {owner} cannot be used: {refusal_words(answer, given, host)}; "
                            "HTTPS answers with the server's own")
            return said is not None
        return said is None or said.get("fingerprint") != answer.get("fingerprint")


# ------------------------------------------------------------------------------------------------ the command line

def add_commands(sub, run):
    """https, https check, https use and https own on an argparse sub-parser list; run(name, args) runs one (each command
    line gives its own, with its place)."""
    p = sub.add_parser("https", help="the server's HTTPS certificate: the one in use, one of the owner's checked or used, "
                                     "the server's own again")
    hsub = p.add_subparsers(dest="https_cmd", metavar="<what>")
    p.set_defaults(fn=lambda a: run("https-show", a))
    for name, words in (("check", "whether the server's HTTPS can take a certificate of the owner's (nothing kept)"),
                        ("use", "answer HTTPS with a certificate of the owner's, checked first (the edge starts again)")):
        c = hsub.add_parser(name, help=words)
        c.add_argument("chain", help="the certificate chain, a PEM file: the certificate, then the authorities between")
        c.add_argument("key", help="its private key, a PEM file without a password")
        c.add_argument("--ca", metavar="AUTHORITY", help="the owner's own authority (PEM) the chain ends at; none for a "
                                                         "public one")
        c.set_defaults(fn=lambda a, name=name: run(f"https-{name}", a))
    hsub.add_parser("own", help="answer HTTPS with the server's own certificate again").set_defaults(
        fn=lambda a: run("https-own", a))
    return hsub


def dispatch(commands, name, args):
    """Runs the command name (add_commands' names) on an Https; its exit status."""
    table = {
        "https-show": lambda: commands.show(),
        "https-check": lambda: commands.check(args.chain, args.key, args.ca),
        "https-use": lambda: commands.use(args.chain, args.key, args.ca),
        "https-own": lambda: commands.own(),
    }
    return table[name]()
