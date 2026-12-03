"""A directory (Active Directory, OpenLDAP, FreeIPA, 389 Directory Server, any LDAP version 3 server), through ldap3: a person
found by the owner's filter with what they typed escaped, their password checked by a bind as their own entry, their groups.

Every connection is encrypted before anything is sent: LDAPS, or StartTLS on ldap://, with the certificate checked by name
(certs.context). A referral is never followed: it would take the service account's password to a server nobody named. 3 s to
connect to an address (the next of the provider's is tried then), 5 s an operation."""

import contextlib
import re
import ssl
import time
import urllib.parse
import uuid

from . import mapping, presets, reach
from .errors import SignInError

CONNECT_SECONDS = 3
OPERATION_SECONDS = 5

# The longest a whole look takes where the caller names no end: to connect, and the four or five questions of a sign-in.
WHOLE_SECONDS = 10

# How far up a person's groups' own groups are followed, where the directory does not do it itself, and the most groups looked
# at on the way (a person in hundreds of them is found by the directory's own rule, or not by their groups).
GROUP_DEPTH = 8
GROUPS_MOST = 500

# How long an address that did not answer is tried last, in seconds: the next sign-ins go to the directory's other server.
LAST_FOR = 60
_slow = {}

# How long the part of a sign-in after the person was found took the last time, by the provider: what a person who is not
# there is made to wait.
_took = {}

# Active Directory's own rule for "in this group, or in a group that is".
IN_CHAIN = "1.2.840.113556.1.4.1941"
# The request for how a password stands (locked, ran out, to be changed first), which OpenLDAP and 389 Directory Server
# answer beside a bind.
PASSWORD_POLICY = "1.3.6.1.4.1.42.2.27.8.5.1"
START_TLS = "1.3.6.1.4.1.1466.20037"

# LDAP's result codes that are told apart here.
OK, SIZE_LIMIT, REFERRAL, NO_SUCH_OBJECT, BAD_DN, CREDENTIALS = 0, 4, 10, 32, 34, 49


def _ldap3():
    """The library, or the reason there is none (a host install updated without its packages)."""
    try:
        import ldap3
    except ImportError as e:
        raise SignInError("no_library", library="ldap3") from e
    return ldap3


def escape(text):
    """A text as a filter takes it: letters, digits and the few signs every login has as they are, every other character as the
    bytes it is (RFC 4515), so that no star, bracket or backslash of it is the filter's."""
    return "".join(c if re.match(r"[A-Za-z0-9@._-]", c) else "".join(f"\\{b:02x}" for b in c.encode("utf-8", "replace"))
                   for c in str(text))


def address_of(url):
    """A directory's address taken apart: (its host, its port, whether it begins encrypted)."""
    at = urllib.parse.urlsplit(url)
    ldaps = at.scheme == "ldaps"
    return at.hostname, at.port or (636 if ldaps else 389), ldaps


class Directory:
    """One connection to a provider's directory, read as its service account: the first of the addresses that answers. Used in
    a with block; every wait in it ends at until."""

    def __init__(self, provider, db=None, until=None, urls=None, seen=None):
        self.provider = provider
        self.settings = provider.settings
        self.until = until or reach.within(WHOLE_SECONDS)
        # Opened before anything is asked: a secret that does not open needs no connection.
        self.account = self.settings["bind_dn"]
        self.password = provider.secret(db, "bind_password") if self.account else ""
        self.context = lambda: reach.context_of(provider, db)
        now = time.monotonic()
        # An address that did not answer a moment ago after the others, in the owner's order otherwise.
        self.urls = list(urls) if urls else sorted(self.settings["urls"], key=lambda u: _slow.get((provider.id, u), 0) > now)
        self.con = None
        self.socket = None
        self.way = ()
        self.at = ""
        # Told what the connection is, for the test's lines ("ms", "version", "subject"), where somebody asks.
        self.seen = {} if seen is None else seen

    def __enter__(self):
        ldap3 = _ldap3()
        first = None
        for n, url in enumerate(self.urls):
            # Each address has its share of the time: the second of two is still asked when the first took all of its own.
            share = reach.within(max(0.0, self.until - time.monotonic()) / (len(self.urls) - n))
            try:
                self._open(ldap3, url, min(share, reach.within(CONNECT_SECONDS)))
                _slow.pop((self.provider.id, url), None)
                return self
            except SignInError as e:
                self.close()
                if e.why in ("bind_wrong", "bind_off", "ca_unreadable", "client_cert_unreadable"):
                    # The same answer from every server of the directory; a wrong password given to each would lock the account.
                    raise
                if len(self.urls) > 1:
                    _slow[(self.provider.id, url)] = time.monotonic() + LAST_FOR
                # The first address' reason is the one shown: it is the one the owner wrote first.
                first = first or e
        raise first or SignInError("bad_address", address="")

    def __exit__(self, *_):
        self.close()

    def close(self):
        """The connection ended; what the other side makes of it does not matter."""
        if self.socket is not None:
            with contextlib.suppress(OSError):
                self.socket.close()
        self.socket = None

    def _open(self, ldap3, url, until):
        """Connected to url, encrypted, and signed in as the service account. until: the connection's own end; the questions
        after it have the whole look's."""
        host, port, ldaps = address_of(url)
        self.at = reach.at_of(host, port)
        context = self.context()

        def dial():
            """A connection at the moment TLS begins: at once, or after the directory agreed to StartTLS."""
            began = time.monotonic()
            self.socket = reach.connect(host, port, until)
            self.seen.setdefault("ms", max(1, round(1000 * (time.monotonic() - began))))
            if not ldaps:
                self._use(ldap3, host, port)
                if self._asked(lambda: self.con.extended(START_TLS)) != OK:
                    raise SignInError("tls_none", address=self.at)
            return self.socket

        # (Kept for a connection that is cut before its first answer, _asked().)
        self.way = (dial, context, host, self.at)
        self.socket = reach.secure(*self.way)
        self.seen.update(version=self.socket.version(), subject=reach.subject_of(self.socket))
        self._use(ldap3, host, port)
        # Each question its own time, and all of them the look's.
        self._until(OPERATION_SECONDS)
        if self.account and self._bind(self.account, self.password) != OK:
            raise self._bind_refused()

    def _use(self, ldap3, host, port):
        """The library set on the open socket. No schema is read (a sign-in needs none), no referral followed, no name
        checked against a schema that is not there."""
        server = ldap3.Server(host, port=port, use_ssl=False, get_info=ldap3.NONE)
        self.con = ldap3.Connection(server, auto_bind=ldap3.AUTO_BIND_NONE, auto_referrals=False, check_names=False,
                                    raise_exceptions=False)
        self.con.socket = self.socket
        self.con.closed = False
        self.con.strategy._outstanding = {}
        self.con.strategy._start_listen()

    def _until(self, seconds):
        """The next question's end: seconds from now, or the look's own end where that is sooner."""
        self.socket.until = min(self.until, reach.within(seconds))

    def _asked(self, ask):
        """One question put to the directory: its result's code. What ended the connection instead is raised by name."""
        from ldap3.core import exceptions
        began = time.monotonic()
        try:
            ask()
        except exceptions.LDAPInvalidFilterError:
            raise
        except (exceptions.LDAPException, ValueError, IndexError, KeyError, TypeError, OSError, RecursionError) as e:
            failed = self.socket.failed if self.socket is not None else None
            if self.socket is not None and self.socket.first not in (b"", b"\x30"):
                # Every LDAP message begins with this byte: something else answers there.
                raise SignInError("not_ldap", address=self.at) from e
            if isinstance(failed, OSError):
                error = reach.tls_error(failed, self.at, seconds=max(1, round(time.monotonic() - began)))
                # Encrypted by now: cut off, not unencrypted.
                raise self._cut() if error.why in ("tls_none", "tls_failed") else error from e
            if isinstance(e, exceptions.LDAPSessionTerminatedByServerError):
                # Closed without a word, or with its notice that it is going down.
                raise self._cut() from e
            # It began like an LDAP message and is none.
            raise SignInError("not_ldap", address=self.at) from e
        return (self.con.result or {}).get("result", -1)

    def _cut(self):
        """Why the directory cut the connection: for want of a client certificate where it was its first question, else for no
        reason it gave."""
        cut = self.socket
        error = reach.asks_who(*self.way) if isinstance(cut, ssl.SSLSocket) and not cut.first else None
        # (That look made a connection of its own, which it has closed.)
        self.socket = cut
        return error or SignInError("no_answer", address=self.at)

    def _bind(self, name, password, policy=False):
        """A bind as name: the result's code. The password goes as the bytes that were typed: the library would change some
        of its characters into others first, which a directory that compares bytes refuses."""
        import ldap3
        self.con.user, self.con.password, self.con.authentication = name, password.encode("utf-8"), ldap3.SIMPLE
        controls = [(PASSWORD_POLICY, False, None)] if policy else None
        return self._asked(lambda: self.con.bind(read_server_info=False, controls=controls))

    def _bind_refused(self):
        """Why the service account was refused."""
        why = self._refused_for()
        return SignInError("bind_off" if why in ("person_off", "person_locked", "password_expired") else "bind_wrong",
                           account=self.account)

    def _refused_for(self):
        """Why the last bind was refused, as a person's reason: Active Directory's own number in its words, the password
        policy's answer, or what the other directories write; password_wrong where nothing says more."""
        result = self.con.result or {}
        words = str(result.get("message") or "")
        # 52e a wrong password, 525 nobody of that name; 530 and 531 not at this hour or from here, 533 switched off, 701 the
        # account ran out; 532 and 773 the password ran out or is changed first; 775 locked.
        number = re.search(r"\bdata ([0-9a-f]+),", words)
        if number:
            return {"530": "person_off", "531": "person_off", "533": "person_off", "701": "person_off", "532": "password_expired",
                    "773": "password_expired", "775": "person_locked"}.get(number.group(1), "password_wrong")
        policy = self._policy()
        if policy is not None:
            # 0 ran out, 1 locked, 2 to be changed first.
            return {0: "password_expired", 1: "person_locked", 2: "password_expired"}.get(policy, "password_wrong")
        for sign, why in ((r"inactivated|disabled", "person_off"), (r"lock|retry limit", "person_locked"), (r"expired", "password_expired")):
            if re.search(sign, words, re.I):
                return why
        return "password_wrong"

    def _policy(self):
        """The password policy's error beside the last bind's answer, or None: its value is a SEQUENCE with the error as a
        number of one byte under the tag [1]."""
        answered = ((self.con.result or {}).get("controls") or {}).get(PASSWORD_POLICY)
        value = answered.get("value") if answered else None
        if not isinstance(value, (bytes, bytearray)) or len(value) < 2 or value[0] != 0x30:
            return None
        at, end = 2, 2 + value[1]
        while at + 2 <= min(end, len(value)):
            tag, size = value[at], value[at + 1]
            if tag == 0x81 and size == 1 and at + 2 < len(value):
                return value[at + 2]
            at += 2 + size
        return None

    def search(self, base, filter_, attributes, most=0, only_this=False, as_set=""):
        """The entries filter_ finds under base (only_this: base's own): ([{"dn", "attributes": {name in lower case: [bytes]}}],
        whether there are more than most). as_set: the filter as the owner set it, for the words: nothing typed is in them."""
        import ldap3
        from ldap3.core import exceptions
        self._until(OPERATION_SECONDS)
        try:
            code = self._asked(lambda: self.con.search(
                base, filter_, ldap3.BASE if only_this else ldap3.SUBTREE, attributes=attributes, size_limit=most,
                time_limit=OPERATION_SECONDS))
        except exceptions.LDAPInvalidFilterError as e:
            raise SignInError("filter_bad", filter=as_set) from e
        if code not in (OK, SIZE_LIMIT):
            raise self._search_refused(code, base, as_set)
        found = []
        for one in self.con.response or []:
            # What else comes among the entries names other servers' places (a domain's other partitions): not followed.
            if one.get("type") == "searchResEntry":
                found.append({"dn": one["dn"], "attributes": {name.split(";")[0].lower(): list(values) for name, values in
                                                              one["raw_attributes"].items()}})
        return found, code == SIZE_LIMIT

    def _search_refused(self, code, base, as_set):
        """Why a search was refused."""
        if code == REFERRAL:
            named = (self.con.result or {}).get("referrals") or [""]
            return SignInError("referred", address=urllib.parse.urlsplit(str(named[0])).netloc or str(named[0]))
        if code in (NO_SUCH_OBJECT, 1, 8, 48, 50, 53) and not self.account:
            # An unnamed reader is refused in as many ways as there are directories, most of them "there is no such place".
            return SignInError("bind_needed")
        if code in (NO_SUCH_OBJECT, BAD_DN, 50):
            return SignInError("base_unknown", base=base)
        if code in (2, 18, 21):
            return SignInError("filter_bad", filter=as_set)
        if code in (3, 11):
            return SignInError("timeout", address=self.at, seconds=OPERATION_SECONDS)
        # Busy, going down, or a trouble of its own.
        return SignInError("no_answer", address=self.at)

    # -------------------------------------------------------------------------------------------- people and groups

    def root(self, of=""):
        """The directory's own name (dc=example,dc=com): the one it calls its default, the one the place of is in, or the
        first that people are kept under. "" where it says none."""
        found, _ = self.search("", "(objectClass=*)", ["defaultNamingContext", "namingContexts"], only_this=True)
        said = found[0]["attributes"] if found else {}
        names = [text_of(v) for v in said.get("namingcontexts", [])]
        for name in sorted(names, key=len, reverse=True):
            # The place people are in is in one of its trees: that tree's name.
            if of and (tidy(of) == tidy(name) or tidy(of).endswith("," + tidy(name))):
                return name
        default = text_of((said.get("defaultnamingcontext") or [b""])[0])
        return default or next((n for n in names if n.lower().startswith("dc=")), names[0] if names else "")

    def base(self):
        """Where people are looked for: the place the owner named, or the directory's own with the preset's part before it."""
        if self.settings["base"]:
            return self.settings["base"]
        root = self.root()
        inside = presets.BASE_IN.get(self.settings["preset"])
        return f"{inside},{root}" if inside and root else root

    def entry(self, login):
        """The one entry a typed login finds. Raises nobody and several."""
        if self.settings["preset"] == "ad" and "\\" in login:
            # EXAMPLE\sena, as Windows writes it: the domain is this directory.
            login = login.rsplit("\\", 1)[1]
        s = self.settings
        wanted = [s["attr_id"], s["attr_login"], s["attr_name"], s["attr_mail"], "memberOf"]
        wanted += [rule["claim"] for rule in self.provider.rules.get("rules") or [] if "claim" in rule]
        # Two are enough to know that there is more than one.
        found, more = self.search(self.base(), s["filter"].replace("{login}", escape(login)),
                                  list(dict.fromkeys(n for n in wanted if n)), most=2, as_set=s["filter"])
        if not found:
            raise SignInError("nobody", login=login)
        if len(found) > 1 or more:
            raise SignInError("several", login=login)
        return found[0]

    def person(self, entry, login):
        """The Person an entry is, with every group they are in."""
        s, has = self.settings, entry["attributes"]
        first = lambda name: text_of(has[name.lower()][0]) if name and has.get(name.lower()) else ""
        raw = (has.get(s["attr_id"].lower()) or [b""])[0]
        # Active Directory's objectGUID is 16 bytes, shown everywhere as the text its tools make of them.
        subject = str(uuid.UUID(bytes_le=bytes(raw))) if s["attr_id"].lower() == "objectguid" and len(raw) == 16 else text_of(raw)
        if not subject:
            raise SignInError("no_subject", attribute=s["attr_id"])
        attributes = {name: [text_of(v) for v in values] for name, values in has.items()}
        # A rule names an attribute as the owner wrote it; the directory's own spelling may have other capitals.
        claims = {**attributes, **{rule["claim"]: attributes.get(rule["claim"].lower(), []) for rule in
                                   self.provider.rules.get("rules") or [] if "claim" in rule}}
        called = first(s["attr_login"]) or login
        return mapping.Person(subject, called, first(s["attr_name"]), first(s["attr_mail"]), self.groups(entry, called), claims)

    def groups(self, entry, login):
        """The places of every group an entry is in, through other groups too."""
        how, named = self.settings["groups"], [text_of(v) for v in entry["attributes"].get("memberof", [])]
        if how == "auto":
            how = "memberof" if named else "search"
        if how == "memberof":
            return self._up(named)
        base = self.settings["groups_base"] or self.root(entry["dn"])
        if how == "chain":
            found, _ = self.search(base, f"(&(objectClass=group)(member:{IN_CHAIN}:={escape(entry['dn'])}))", ["cn"])
            return [one["dn"] for one in found]
        return self._named_in(base, entry["dn"], login)

    def _up(self, named):
        """The groups named, and the ones each of them says it is in itself, level by level, each once."""
        seen = {tidy(dn): dn for dn in named}
        level = list(seen.values())
        for _ in range(GROUP_DEPTH):
            above = []
            for dn in level:
                if len(seen) >= GROUPS_MOST:
                    return list(seen.values())
                try:
                    found, _ = self.search(dn, "(objectClass=*)", ["memberOf"], only_this=True)
                except SignInError as e:
                    if e.why not in ("base_unknown", "bind_needed", "referred"):
                        raise
                    # A group the service account may not read, or one on another server: it is still the person's.
                    continue
                for value in found[0]["attributes"].get("memberof", []) if found else []:
                    name = text_of(value)
                    if tidy(name) not in seen:
                        seen[tidy(name)] = name
                        above.append(name)
            if not above:
                break
            level = above
        return list(seen.values())

    def _named_in(self, base, dn, login):
        """The groups that name the person, and the ones that name those, level by level, each once."""
        seen, level = {}, [(dn, login)]
        for _ in range(GROUP_DEPTH):
            above = []
            for place, name in level:
                marks = {"dn": escape(place), "login": escape(name)}
                wanted = re.sub(r"\{(dn|login)\}", lambda m: marks[m.group(1)], self.settings["groups_filter"])
                found, _ = self.search(base, wanted, ["cn"], most=GROUPS_MOST, as_set=self.settings["groups_filter"])
                for one in found:
                    if tidy(one["dn"]) not in seen and len(seen) < GROUPS_MOST:
                        seen[tidy(one["dn"])] = one["dn"]
                        # A group is in another by its place alone: a login that no entry can have, so that a person called
                        # like it is never taken for it.
                        above.append((one["dn"], "\0"))
            if not above:
                break
            level = above
        return list(seen.values())

    def password_fits(self, entry, login, password):
        """Nothing when the password is the entry's own; raises why it is not, or why they may not sign in with it."""
        self._until(OPERATION_SECONDS)
        code = self._bind(entry["dn"], password, policy=self.settings["preset"] != "ad")
        if code == OK and self._policy() is None:
            return
        # Right, but to be changed first (2), comes with a bind that went well.
        why = self._refused_for() if code != OK else "password_expired"
        raise SignInError(why, login=login)


def text_of(value):
    """An attribute's value as text: what it is in UTF-8, else its bytes in hexadecimal."""
    try:
        return bytes(value).decode("utf-8")
    except UnicodeDecodeError:
        return bytes(value).hex()


def tidy(dn):
    """A place in one spelling, to tell whether two are the same: no spaces around its signs, no capitals."""
    return re.sub(r"\s*([,=])\s*", r"\1", dn).casefold()


def _look(db, provider, until, work):
    """work(directory) on a connection of the provider's, through its gate (reach.pass_through)."""
    until = until or reach.within(WHOLE_SECONDS)
    at = reach.at_of(*address_of(provider.settings["urls"][0])[:2]) if provider.settings["urls"] else ""

    def look():
        """The connection and the work on it."""
        with Directory(provider, db, until) as directory:
            return work(directory)

    return reach.pass_through(provider, at, until, look)


def check(db, provider, login, password, until=None):
    """The Person (mapping.py) whose login and password these are. A person not found takes the time of one that is: the
    answer and its time tell no stranger which names there are. until: the moment it ends by (reach.within). Raises
    SignInError: the reaching ones, secret_*, bind_*, base_unknown, filter_bad, referred, no_subject, several, nobody,
    password_wrong, person_off, person_locked, password_expired. An empty password is password_wrong before anything is asked
    (a directory takes it for nobody at all, and says it signed in)."""
    if not password:
        raise SignInError("password_wrong", login=login)

    def work(directory):
        """The person's entry and groups as the service account sees them, then their own bind, the last on the connection."""
        try:
            entry = directory.entry(login)
        except SignInError as e:
            if e.why in ("nobody", "several"):
                time.sleep(min(_took.get(provider.id, 0.05), max(0.0, directory.until - time.monotonic())))
            raise
        began = time.monotonic()
        person = directory.person(entry, login)
        try:
            directory.password_fits(entry, person.login, password)
        finally:
            _took[provider.id] = min(1.0, time.monotonic() - began)
        return person

    return _look(db, provider, until, work)


def find(db, provider, login, until=None):
    """The Person whose login this is, with no password (the Accounts page's Link, the rules' look at who gets what). Raises
    what check() raises but the password's."""
    return _look(db, provider, until, lambda directory: directory.person(directory.entry(login), login))


def people_in(directory, most=20):
    """The logins of the first people found where the settings look for them, and whether there are more."""
    s, base = directory.settings, directory.base()
    # Everyone the filter could find: a star where a typed login goes.
    found, more = directory.search(base, s["filter"].replace("{login}", "*"), [s["attr_login"]], most=most + 1)
    logins = sorted({text_of(one["attributes"][s["attr_login"].lower()][0]) if one["attributes"].get(s["attr_login"].lower())
                     else one["dn"] for one in found}, key=str.casefold)
    if not logins:
        raise SignInError("base_empty", base=base)
    return logins[:most], more or len(logins) > most


def people(db, provider, most=20, until=None):
    """The logins of the first people found where the settings look for them, and whether there are more: ([...], bool), for
    the test's line. Raises the reaching ones, bind_*, base_unknown, base_empty, filter_bad, referred."""
    return _look(db, provider, until, lambda directory: people_in(directory, most))


def own_base(provider, db=None, until=None):
    """The place the directory itself says its people are in (its default naming context, with the preset's own part before
    it), for a base nobody typed; "" where it says none."""
    return _look(db, provider, until, lambda directory: directory.base())
