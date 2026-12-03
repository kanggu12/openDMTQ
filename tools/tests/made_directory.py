"""A directory for the tests, on this computer: it speaks LDAP over TLS with the certificate it makes, keeps the entries a test
gives it, locks whoever had too many wrong passwords as a real one does, remembers every password it was shown, and answers
wrongly where a test says so (without end, far too deep, cut short): what no real directory can be made to do."""

import contextlib
import datetime
import ipaddress
import os
import shutil
import socketserver
import ssl
import sys
import tempfile
import threading
import time

READER = "cn=reader,dc=example,dc=test"


def certificate(folder):
    """A certificate for 127.0.0.1 that is its own authority: (the file a server loads, its text for a provider's ca)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "a made directory")])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    text = made.public_bytes(pem)
    path = os.path.join(folder, "directory.pem")
    with open(path, "wb") as f:
        f.write(text + key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return path, text.decode("ascii")


def first(value):
    """An attribute's value as the bytes that are sent."""
    return value if isinstance(value, bytes) else str(value).encode("utf-8", "surrogatepass")


def put(tag, *held):
    """One element of a message: its tag, its length, what it holds (bytes, texts or numbers)."""
    held = b"".join(h.to_bytes(h.bit_length() // 8 + 1, "big") if isinstance(h, int) else first(h) for h in held)
    size = len(held)
    return bytes([tag]) + (bytes([size]) if size < 128 else b"\x84" + size.to_bytes(4, "big")) + held


def parts(data):
    """The elements in data: [(tag, what it holds)]; None where the last is not all there yet."""
    out, at = [], 0
    while at < len(data):
        if at + 2 > len(data):
            return None
        size, start = data[at + 1], at + 2
        if size & 128:
            start += size & 127
            size = int.from_bytes(data[at + 2:start], "big")
        if start + size > len(data):
            return None
        out.append((data[at], data[start:start + size]))
        at = start + size
    return out


class Directory(socketserver.ThreadingTCPServer):
    """One directory: entries {place: {attribute: [values]}}, passwords {place: password}; lock_after: how many wrong ones lock
    an entry (0 for never), wrong: how many each had, forgets: the seconds after which they are no longer counted (0 for never),
    shows: how the service account sees it all: "" not at all, "ad" as at Active Directory, "openldap", "389"; own: {place: how many
    wrong ones lock this one entry, by a policy of its own}; hides: whether the service account may not read those; size: the most
    entries of an answer (0 for all); ranges: the most values of an attribute at a time, as Active Directory gives them (0 for all); answers: "", or how it lies ("endless", "deep", "half": no
    values after the first ones). bound: {place: (the code, the words and the password policy's value)} a right password is
    answered with; whoever has to change theirs first (the code 0 and such a value) is told nothing more. shown: every password
    it was shown, with whose."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Asked)
        folder = tempfile.mkdtemp(prefix="odq-directory-")
        try:
            path, self.ca = certificate(folder)
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.load_cert_chain(path)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.url = f"ldaps://127.0.0.1:{self.server_address[1]}"
        self.entries = {"dc=example,dc=test": {"objectClass": ["domain"]}}
        self.passwords, self.wrong, self.shown, self.searched = {READER: "reader"}, {}, [], []
        self.lock_after = self.forgets = self.size = self.ranges = 0
        self.answers, self.bound, self.shows = "", {}, ""
        self.own, self.hides = {}, False
        # When each one's wrong passwords were, and how much later it is there than here.
        self.times, self.later = {}, 0

    def person(self, login, password="pw", subject=None, groups=(), under="ou=people,dc=example,dc=test", **more):
        """A person kept: their place."""
        place = f"uid={login},{under}"
        self.entries[place] = {"objectClass": ["inetOrgPerson"], "uid": [login], "entryUUID": [login + "-id" if subject is None else subject],
                               "cn": [login], "memberOf": list(groups), **more}
        self.passwords[place] = password
        return place

    def group(self, name, under="ou=groups,dc=example,dc=test", of=()):
        """A group kept: its place. of: the groups it is in itself."""
        place = f"cn={name},{under}"
        self.entries[place] = {"objectClass": ["groupOfNames"], "cn": [name], "member": ["cn=nobody"], "memberOf": list(of)}
        return place

    def settings(self, **more):
        """The settings of a provider that asks it."""
        return {"preset": "openldap", "urls": [self.url], "base": "ou=people,dc=example,dc=test", "bind_dn": READER, "ca": self.ca, **more}

    def had(self, place, *wrong):
        """The wrong passwords of a person that count, with one more where the moment of it is given."""
        now, times = time.time() + self.later, self.times.setdefault(place, [])
        times += wrong
        last = times[-1] if times else 0
        # OpenLDAP forgets them one by one, the others all together.
        self.times[place] = times = [t for t in times if not self.forgets or (t if self.shows == "openldap" else last) + self.forgets > now]
        self.wrong[place] = len(times)
        if not times:
            del self.wrong[place]
        return len(times)

    def seen(self, place):
        """What the service account sees of how a person is locked, or of how anyone is: the real ones' own attributes and forms."""
        times, written = self.times.get(place, []), lambda at: time.strftime("%Y%m%d%H%M%S", time.gmtime(at - self.later))
        locked = bool(self.locks(place)) and len(times) >= self.locks(place)
        # Whose policy it is, which each of them shows on the entry itself.
        named = {} if place not in self.own else \
            {"msDS-ResultantPSO" if self.shows == "ad" else "pwdPolicySubentry": [self.policy_of(place)]}
        if self.shows == "ad":
            if place == "dc=example,dc=test":
                return {"lockoutThreshold": [self.lock_after], "lockOutObservationWindow": [-self.forgets * 10 ** 7]}
            # (The count stays as it was until the next wrong one, however long ago the last was.)
            return {"badPwdCount": [len(times)], "badPasswordTime": [int((times[-1] - self.later + 11644473600) * 10 ** 7) if times else 0],
                    "msDS-User-Account-Control-Computed": [16 if locked else 0], **named}
        if self.shows == "openldap" and times:
            return {**named, "pwdFailureTime": [written(t) + ".244926Z" for t in times], **({"pwdAccountLockedTime": [written(times[-1]) + "Z"]} if locked else {})}
        if self.shows == "389" and place == "cn=config":
            return {"passwordLockout": ["on"], "passwordMaxFailure": [self.lock_after], "passwordResetFailureCount": [self.forgets]}
        if self.shows == "389" and times:
            return {**named, "passwordRetryCount": [len(times)], "retryCountResetTime": [written(times[-1] + self.forgets) + "Z"],
                    **({"accountUnlockTime": [written(times[-1] + 3600) + "Z"]} if locked else {})}
        return named

    def locks(self, place):
        """The wrong password that locks an entry, 0 for none."""
        return self.own.get(place, self.lock_after)

    def policy_of(self, place):
        """The place of an entry's own policy."""
        name = place.split(",")[0].partition("=")[2]
        return {"ad": f"cn={name},cn=Password Settings Container,cn=System,dc=example,dc=test",
                "389": f"cn=policy of {name},cn=nsPwPolicyContainer,ou=people,dc=example,dc=test"}.get(
                    self.shows, f"cn={name},ou=own,dc=example,dc=test")

    def policies(self):
        """Its configuration and policies as entries of their own, where the service account sees them."""
        return {**self.everyones(), **({} if self.hides else {self.policy_of(place): self.written(most) for place, most in self.own.items()})}

    def written(self, most):
        """The policy of one entry that locks after most wrong ones, in each one's own words; 389 Directory Server's leaves out what is as
        it is everywhere (three)."""
        if self.shows == "ad":
            return {"objectClass": ["msDS-PasswordSettings"], "msDS-LockoutThreshold": [most], "msDS-LockoutObservationWindow": [-self.forgets * 10 ** 7]}
        if self.shows == "389":
            # (It answers by the first of its two names for each that it is asked for.)
            return {"objectClass": ["passwordPolicy"], "pwdLockout": ["on"], "pwdFailureCountInterval": [self.forgets],
                    **({} if most == 3 else {"pwdMaxFailure": [most]})}
        return {"objectClass": ["pwdPolicy"], "pwdLockout": ["TRUE"], "pwdFailureCountInterval": [self.forgets], "pwdMaxFailure": [most]}

    def everyones(self):
        """What stands for whoever has no policy of their own."""
        if self.shows == "openldap":
            most = {"objectClass": ["pwdPolicy"], "pwdLockout": ["TRUE"], "pwdFailureCountInterval": [self.forgets]}
            return {"cn=staff,ou=policies,dc=example,dc=test": {**most, "pwdMaxFailure": [self.lock_after]},
                    "cn=machines,ou=policies,dc=example,dc=test": {**most, "pwdMaxFailure": [50]},
                    "cn=open,ou=policies,dc=example,dc=test": {**most, "pwdLockout": ["FALSE"], "pwdMaxFailure": [1]}}
        return {"cn=config": {"objectClass": ["nsslapdConfig"]}} if self.shows == "389" else {}

    def handle_error(self, request, client_address):
        """A visitor that went away in the middle of something is no trouble; a mistake of this module's is said."""
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)

    def __enter__(self):
        self.running = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.running.start()
        return self

    def __exit__(self, *_):
        self.shutdown()
        self.server_close()


class Asked(socketserver.StreamRequestHandler):
    """One connection to it."""

    # An answer's last message goes out at once, not once its first was confirmed.
    disable_nagle_algorithm = True

    def handle(self):
        """Every question until the other side is gone."""
        with contextlib.suppress(OSError), self.server.context.wrap_socket(self.request, server_side=True) as self.con:
            waiting = b""
            while True:
                came = self.con.recv(65536)
                if not came:
                    return
                waiting += came
                asked = parts(waiting)
                if asked is None:
                    # Not all of it yet.
                    continue
                waiting = b""
                for _, message in asked:
                    (_, number), (kind, held), *_ = parts(message)
                    self.number = int.from_bytes(number, "big")
                    if kind not in (0x60, 0x63):
                        return
                    (self.bind if kind == 0x60 else self.search)(parts(held))

    def say(self, body):
        """One message of an answer."""
        self.con.sendall(put(0x30, put(2, self.number), body))

    def end(self, kind, code, words="", policy=b""):
        """The last message of one: 0x61 a bind's, 0x65 a search's. policy: how the password stands, as the value beside a bind's."""
        beside = put(0xA0, put(0x30, put(4, "1.3.6.1.4.1.42.2.27.8.5.1"), put(4, policy))) if policy else b""
        self.say(put(kind, put(10, code), put(4, ""), put(4, words)) + beside)

    def bind(self, asked):
        """A password looked at, and counted as real directories do: whoever is locked is told so whatever it is."""
        s, place, password = self.server, asked[1][1].decode(), asked[2][1].decode("utf-8", "replace")
        if place != READER:
            s.shown.append((place, password))
        locked = s.locks(place) and s.had(place) >= s.locks(place)
        if place and not locked and s.passwords.get(place) == password:
            s.wrong.pop(place, None)
            s.times.pop(place, None)
            code, words, policy = s.bound.get(place, (0, "", b""))
            self.stopped = code == 0 and policy != b""
            return self.end(0x61, code, words, policy)
        s.had(place, time.time() + s.later)
        return self.end(0x61, 49, "account locked" if locked else "")

    def search(self, asked):
        """The entries a filter finds."""
        s, base, only = self.server, asked[0][1].decode().casefold(), asked[1][1] == b"\0"
        s.searched.append(base)
        if getattr(self, "stopped", False):
            return self.end(0x65, 53)
        if s.answers == "endless":
            while True:
                self.entry("uid=x,dc=example,dc=test", {"uid": ["x" * 60000]})
        if s.answers == "deep":
            self.con.sendall(b"\x30\x80" * 200000)
        if not base:
            self.entry("", {"namingContexts": ["dc=example,dc=test"]})
            return self.end(0x65, 0)
        self.wanted = [name.decode() for _, name in parts(asked[7][1])]
        if s.answers == "half" and any(";range=" in name for name in self.wanted):
            # Busy.
            return self.end(0x65, 51)
        found = [(place, {**has, **s.seen(place)}) for place, has in {**s.entries, **s.policies()}.items()
                 if (place.casefold() == base or not only and place.casefold().endswith("," + base)) and self.fits(asked[6], has)]
        most = min(x for x in (int.from_bytes(asked[3][1], "big"), s.size, 10 ** 9) if x)
        for place, has in found[:most]:
            self.entry(place, has)
        # 4: there were more than it gives.
        return self.end(0x65, 4 if len(found) > most else 0)

    def entry(self, place, has):
        """One entry of an answer, every attribute of it."""
        s, shown = self.server, {}
        for name, values in has.items():
            # "memberOf;range=50-*": from that one on.
            begin = next((int(w.rpartition("=")[2].split("-")[0]) for w in getattr(self, "wanted", ()) if w.startswith(name + ";range=")), 0)
            if s.ranges and len(values) > s.ranges:
                end = begin + s.ranges
                shown.update({name: [], f"{name};range={begin}-{end - 1 if end < len(values) else '*'}": values[begin:end]})
            else:
                shown[name] = values
        self.say(put(0x64, put(4, place), put(0x30, *(put(0x30, put(4, name), put(0x31, *(put(4, first(v)) for v in values)))
                                                       for name, values in shown.items()))))

    def fits(self, asked, has):
        """Whether an entry is what a filter says: 0xa0 and, 0xa1 or, 0xa2 not, 0xa3 is, 0x87 has any."""
        kind, held = asked
        if kind in (0xA0, 0xA1):
            return (all if kind == 0xA0 else any)(self.fits(one, has) for one in parts(held))
        if kind == 0xA2:
            return not self.fits(parts(held)[0], has)
        if kind not in (0xA3, 0x87):
            return False
        name, wanted = (held, None) if kind == 0x87 else (parts(held)[0][1], parts(held)[1][1].decode("utf-8", "replace").casefold())
        values = next((v for k, v in has.items() if k.casefold() == name.decode().casefold()), [])
        return bool(values) if wanted is None else any(first(v).decode("utf-8", "replace").casefold() == wanted for v in values)
