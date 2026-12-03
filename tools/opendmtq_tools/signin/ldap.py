"""A directory (Active Directory, OpenLDAP, FreeIPA, 389 Directory Server, any LDAP version 3 server), through ldap3: a person
found by the owner's filter with what they typed escaped, their password checked by a bind as their own entry, their groups.

Every connection is encrypted before anything is sent: LDAPS, or StartTLS on ldap://, with the certificate checked by name
(certs.context). A referral is never followed: it would take the service account's password to a server nobody named. 3 s to
connect to an address (the next of the provider's is tried then), 5 s an operation."""

import calendar
import contextlib
import re
import ssl
import time
import urllib.parse
import uuid

from . import mapping, presets, reach
from .errors import SignInError
from .limits import Lock
from .mapping import tidy

CONNECT_SECONDS = 3
OPERATION_SECONDS = 5

# The longest a whole look takes where the caller names no end: to connect, and the four or five questions of a sign-in.
WHOLE_SECONDS = 10

# How far up a person's groups' own groups are followed, where the directory does not do it itself, and the most groups looked
# at on the way (a person in hundreds of them is found by the directory's own rule, or not by their groups).
GROUP_DEPTH = 8
GROUPS_MOST = 500

# The longest answer to one question, in bytes: a person in thousands of groups has a tenth of it.
ANSWER_MOST = 4 << 20

# What a group is in any directory: by its kind, or by having members.
GROUP = ("(|(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup)"
         "(objectClass=groupOfEntries)(member=*)(uniqueMember=*)(memberUid=*))")
# Active Directory gives an attribute's first 1,500 values under a name that says so (memberOf;range=0-1499), and the next ones
# when it is asked for them: this many times at most.
PART = re.compile(r";range=\d+-(\d+)\Z", re.I)
PARTS_MOST = 40
# The digits of a place in such a list: one that is longer is a number nobody reads.
PART_DIGITS = 9

# What the directories keep of a person's wrong passwords: Active Directory's count, when the last one was, whether they are locked
# and the policy of their own; a password policy's times, lock and place (OpenLDAP); 389 Directory Server's count, when it begins
# anew and when a lock ends.
COUNTS = ("badPwdCount", "badPasswordTime", "msDS-User-Account-Control-Computed", "msDS-ResultantPSO",
          "pwdFailureTime", "pwdAccountLockedTime", "pwdPolicySubentry",
          "passwordRetryCount", "retryCountResetTime", "accountUnlockTime")
# What says that a person may not sign in whatever their password is, beside a lock: Active Directory's switch and the end of their
# account; 389 Directory Server's and FreeIPA's switch; FreeIPA's end.
STANDS = ("userAccountControl", "accountExpires", "nsAccountLock", "krbPrincipalExpiration")
# What a policy says of them: how many lock an account, and after how long one is forgotten; OpenLDAP's names, then 389's.
POLICY = ("pwdLockout", "pwdMaxFailure", "pwdFailureCountInterval", "pwdLockoutDuration",
          "passwordLockout", "passwordMaxFailure", "passwordResetFailureCount")
# Active Directory counts time in tenths of a microsecond, from 1601 on.
AD_SECOND, AD_BEGAN = 10 ** 7, 11644473600
# The most wrong passwords a directory can count or lock after (Active Directory's end). A number beyond it says nothing, and no
# list is made as long as a directory says.
COUNT_MOST = 65535
# The wrong password that is taken for the one that locks a person whose own policy is there and is not shown: the second, which
# is the fewest that a directory is set to.
UNSEEN = 2
# What 389 Directory Server locks after, and forgets after, where a policy that locks says neither.
DS_FAILURES, DS_FORGETS = 3, 600
# A length of time that is none: Active Directory means "never" by one, and no policy has a longer one.
NEVER = 366 * 86400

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
# What the directories that have no number for it write of an account that was switched off.
OFF = r"inactivated|disabled"
# FreeIPA's words for an account that came to its end, and for one it locked.
ENDED, LOCKED = r"principal\) is expired", r"lock|retry limit|too many failed"

# LDAP's result codes that are told apart here.
OK, SIZE_LIMIT, REFERRAL, NO_SUCH_OBJECT, BAD_DN, CREDENTIALS = 0, 4, 10, 32, 34, 49


def library():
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
        ldap3 = library()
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
        # Signed in with a password that is to be changed first, it may read nothing: said of the account here, where every
        # question after it would be refused for a reason of its own.
        if self.account and (self._bind(self.account, self.password, self._has_policy()) != OK or self._policy() is not None):
            raise self._bind_refused()

    def _use(self, ldap3, host, port):
        """The library set on the open socket. No schema is read (a sign-in needs none), no referral followed, no name
        checked against a schema that is not there."""
        server = ldap3.Server(host, port=port, use_ssl=False, get_info=ldap3.NONE)
        # (An attribute in parts is read here, _rest(): the library says nothing where a part does not come.)
        self.con = ldap3.Connection(server, auto_bind=ldap3.AUTO_BIND_NONE, auto_referrals=False, auto_range=False,
                                    return_empty_attributes=False, check_names=False, raise_exceptions=False)
        self.con.socket = self.socket
        self.con.closed = False
        self.con.strategy._outstanding = {}
        self.con.strategy._start_listen()

    def _until(self, seconds):
        """The next question's end: seconds from now, or the look's own end where that is sooner; and how long its answer may be."""
        self.socket.until = min(self.until, reach.within(seconds))
        self.socket.room = ANSWER_MOST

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
            if isinstance(failed, OSError) and not isinstance(failed, reach.TooMuch):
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

    def _has_policy(self):
        """Whether the directory is asked how a password stands beside a bind: Active Directory says it in its own words."""
        return self.settings["preset"] != "ad"

    def _bind_refused(self):
        """Why the service account was refused."""
        why = self._refused_for()
        return SignInError("bind_off" if why in ("person_off", "person_expired", "person_locked", "password_expired") else "bind_wrong",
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
            return {"530": "person_off", "531": "person_off", "533": "person_off", "701": "person_expired", "532": "password_expired",
                    "773": "password_expired", "775": "person_locked"}.get(number.group(1), "password_wrong")
        policy = self._policy()
        if policy is not None and not re.search(OFF, words, re.I):
            # 0 ran out, 1 locked, 2 to be changed first. (389 Directory Server calls an account that was switched off locked
            # here, and only its words tell the two apart.)
            return {0: "password_expired", 1: "person_locked", 2: "password_expired"}.get(policy, "password_wrong")
        for sign, why in ((OFF, "person_off"), (ENDED, "person_expired"), (LOCKED, "person_locked"), (r"expired", "password_expired")):
            if re.search(sign, words, re.I):
                return why
        return "password_wrong"

    def _policy(self):
        """The password policy's error beside the last bind's answer, or None: its value is a SEQUENCE with the error as a
        number of one byte under the tag [1]. (How long a password is still good for, under [0], stops nobody.)"""
        answered = ((self.con.result or {}).get("controls") or {}).get(PASSWORD_POLICY)
        value = answered.get("value") if answered else None
        if not isinstance(value, (bytes, bytearray)):
            return None
        held = next((one for tag, one in _elements(bytes(value)) if tag == 0x30), b"")
        return next((one[0] for tag, one in _elements(held) if tag == 0x81 and len(one) == 1), None)

    def search(self, base, filter_, attributes, most=0, only_this=False, as_set=""):
        """The entries filter_ finds under base (only_this: base's own): ([{"dn", "attributes": {name in lower case: [bytes]}, "cut":
        whether an attribute has more values than these}], whether there are more entries). as_set: the filter as the owner set it,
        for the words: nothing typed is in them."""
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
                has, cut = {}, False
                for name, values in one["raw_attributes"].items():
                    # (Beside its first values' own name, Active Directory gives the plain one with none.)
                    mine = has.setdefault(name.split(";")[0].lower(), [])
                    mine += values or []
                    part = PART.search(name)
                    if part and len(part.group(1)) > PART_DIGITS:
                        cut = True
                    elif part:
                        rest, short = self._rest(one["dn"], name.split(";")[0], int(part.group(1)) + 1)
                        mine += rest
                        cut = cut or short
                found.append({"dn": one["dn"], "attributes": has, "cut": cut})
        return found, code == SIZE_LIMIT

    def _rest(self, dn, name, at):
        """An attribute's values from the at-th on, part by part; and whether there are more than the directory gave."""
        out = []
        for _ in range(PARTS_MOST):
            code = self._asked(lambda n=f"{name};range={at}-*": self.con.search(dn, "(objectClass=*)", "BASE", attributes=[n]))
            entry = next((one for one in self.con.response or [] if one.get("type") == "searchResEntry"), None)
            if code != OK or entry is None:
                return out, True
            given = {k: v for k, v in entry["raw_attributes"].items() if k.lower().startswith(name.lower() + ";range=")}
            for values in given.values():
                out += values or []
            part = next((p for p in map(PART.search, given) if p), None)
            if part is None:
                # "range=3000-*": the last of them. No answer of the kind: not given.
                return out, not given
            if len(part.group(1)) > PART_DIGITS:
                return out, True
            at = int(part.group(1)) + 1
        return out, True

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
        return self._inside(presets.BASE_IN, self.root())

    def groups_base(self, of):
        """Where groups are looked for: the place the owner named, or the tree that the place of is in with the preset's part before it."""
        return self.settings["groups_base"] or self._inside(presets.GROUPS_IN, self.root(of))

    def _inside(self, places, root):
        """A tree's name with the preset's part of it in front, where it has one."""
        inside = places.get(self.settings["preset"])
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

    def _subject(self, has):
        """The lasting id among an entry's attributes, "" for none."""
        raw = (has.get(self.settings["attr_id"].lower()) or [b""])[0]
        # Active Directory's objectGUID is 16 bytes, shown everywhere as the text its tools make of them.
        return str(uuid.UUID(bytes_le=bytes(raw))) if self.settings["attr_id"].lower() == "objectguid" and len(raw) == 16 else text_of(raw)

    def subject_of(self, attribute, subject):
        """The lasting id of the one whose attribute, the one it was kept by until now, is subject: "" for nobody."""
        value = escape(subject)
        if attribute.lower() == "objectguid":
            with contextlib.suppress(ValueError):
                value = "".join(f"\\{b:02x}" for b in uuid.UUID(subject).bytes_le)
        found, more = self.search(self.base(), f"({attribute}={value})", [self.settings["attr_id"]], most=2)
        made = self._subject(found[0]["attributes"]) if len(found) == 1 and not more else ""
        return made if mapping.is_subject(made) else ""

    def person(self, entry, login):
        """The Person an entry is, with every group they are in."""
        s, has = self.settings, entry["attributes"]
        first = lambda name: text_of(has[name.lower()][0]) if name and has.get(name.lower()) else ""
        subject = self._subject(has)
        if not mapping.is_subject(subject):
            # None, or one that no database keeps as it is: cut or changed it could be another person's.
            raise SignInError("no_subject", attribute=s["attr_id"])
        attributes = {name: [text_of(v) for v in values] for name, values in has.items()}
        # A rule names an attribute as the owner wrote it; the directory's own spelling may have other capitals.
        claims = {**attributes, **{rule["claim"]: attributes.get(rule["claim"].lower(), []) for rule in
                                   self.provider.rules.get("rules") or [] if "claim" in rule}}
        called = first(s["attr_login"]) or login
        groups, cut = self.groups(entry, called)
        return mapping.Person(subject, called, first(s["attr_name"]), first(s["attr_mail"]), groups, claims, cut,
                              self._meant(groups, entry["dn"]))

    def groups(self, entry, login):
        """The places of every group an entry is in, through other groups too; and whether there are more than these."""
        how, named = self.settings["groups"], [text_of(v) for v in entry["attributes"].get("memberof", [])]
        # (FreeIPA lists the rules that name a person too, who may log in where and who may be root: those have a number for a name.)
        named = [one for one in named if not one.lower().startswith("ipauniqueid=")]
        if how == "auto":
            how = "memberof" if named else "search"
        if how == "memberof":
            return self._up(named, entry["cut"])
        base = self.groups_base(entry["dn"])
        if how == "chain":
            found, more = self.search(base, f"(&(objectClass=group)(member:{IN_CHAIN}:={escape(entry['dn'])}))", ["cn"])
            return [one["dn"] for one in found], more
        return self._named_in(base, entry["dn"], login)

    def _meant(self, groups, dn):
        """The rules' names without a place that are groups of this person's: each the one group of its name. (providers.add()
        puts the place into the rule; a name alone is one kept while the directory did not answer.)"""
        names = {mapping.own_name(g).casefold() for g in groups}
        places, out = {tidy(g) for g in groups}, set()
        for rule in self.provider.rules.get("rules") or []:
            name = rule.get("group", "")
            if name and not mapping.is_place(name) and name.strip().casefold() in names:
                if tidy(self.group_place(name, dn)) in places:
                    out.add(name)
        return out

    def group_place(self, name, of=""):
        """The place of the one group with that name. Raises group_unknown, and group_twice with the places of all of them. of: a
        place in the tree it is looked for in, where the directory has several."""
        base = self.groups_base(of or self.settings["base"])
        found, more = self.search(base, f"(&(cn={escape(name.strip())}){GROUP})", ["cn"], most=10)
        if not found:
            raise SignInError("group_unknown", group=name)
        if len(found) > 1 or more:
            raise SignInError("group_twice", group=name, places="; ".join(one["dn"] for one in found))
        return found[0]["dn"]

    def _up(self, named, cut):
        """The groups named, and the ones each of them says it is in itself, level by level, each once; and whether there are more
        (cut: the directory did not give all of the person's own)."""
        seen = {tidy(dn): dn for dn in named}
        level = list(seen.values())
        for _ in range(GROUP_DEPTH):
            above = []
            for dn in level:
                if len(seen) >= GROUPS_MOST:
                    return list(seen.values()), True
                try:
                    found, _ = self.search(dn, "(objectClass=*)", ["memberOf"], only_this=True)
                except SignInError as e:
                    if e.why not in ("base_unknown", "bind_needed", "referred"):
                        raise
                    # A group the service account may not read, or one on another server: it is still the person's.
                    continue
                cut = cut or any(one["cut"] for one in found)
                for value in found[0]["attributes"].get("memberof", []) if found else []:
                    name = text_of(value)
                    if tidy(name) not in seen:
                        seen[tidy(name)] = name
                        above.append(name)
            if not above:
                return list(seen.values()), cut
            level = above
        # Further up than anyone builds them: what is there is not known.
        return list(seen.values()), True

    def _named_in(self, base, dn, login):
        """The groups that name the person, and the ones that name those, level by level, each once; and whether there are more."""
        seen, level = {}, [(dn, login)]
        for _ in range(GROUP_DEPTH):
            above = []
            for place, name in level:
                marks = {"dn": escape(place), "login": escape(name)}
                wanted = re.sub(r"\{(dn|login)\}", lambda m: marks[m.group(1)], self.settings["groups_filter"])
                found, more = self.search(base, wanted, ["cn"], most=GROUPS_MOST, as_set=self.settings["groups_filter"])
                if more or len(seen) >= GROUPS_MOST:
                    return list({**seen, **{tidy(one["dn"]): one["dn"] for one in found}}.values()), True
                for one in found:
                    if tidy(one["dn"]) not in seen:
                        seen[tidy(one["dn"])] = one["dn"]
                        # A group is in another by its place alone: a login that no entry can have, so that a person called
                        # like it is never taken for it.
                        above.append((one["dn"], "\0"))
            if not above:
                return list(seen.values()), False
            level = above
        return list(seen.values()), True

    # -------------------------------------------------------------------------------------------- the lock

    def _if_shown(self, ask, none):
        """ask(), or none where the directory refuses to say: nobody is kept out for what only some directories show. What ended
        the connection is raised."""
        try:
            return ask()
        except SignInError:
            if self.socket is None or self.socket.failed is not None:
                raise
            return none

    def _read(self, dn, names):
        """An entry's attributes as search() gives them, {} for one that is not there or may not be read."""
        found = self._if_shown(lambda: self.search(dn, "(objectClass=*)", list(names), only_this=True)[0], [])
        return found[0]["attributes"] if found else {}

    def lock(self, dn=""):
        """How the directory locks the person at dn (limits.Lock), as far as the service account may see it, now. With no dn, how
        it locks anyone who has no rules of their own."""
        has = self._read(dn, COUNTS) if dn else {}
        root = self._if_shown(lambda: self.root(dn or self.settings["base"]), "")
        if self.settings["preset"] == "ad" or has.get("badpwdcount"):
            return self._lock_ad(has, root)
        return self._lock_policy(has, root)

    def _lock_ad(self, has, root):
        """Active Directory's: a policy of the person's own, else the domain's. Everyone sees that somebody has one of their own, and
        what it says is shown to administrators, unless somebody else was given the right."""
        own = text_of((has.get("msds-resultantpso") or [b""])[0])
        names = ("msDS-LockoutThreshold", "msDS-LockoutObservationWindow") if own else ("lockoutThreshold", "lockOutObservationWindow")
        said = self._read(own or root, names)
        limit, window = number(said, names[0], COUNT_MOST), _forgets(abs(number(said, names[1]) or 0) // AD_SECOND)
        if own and limit is None:
            limit, window = UNSEEN, 0
        last = (number(has, "badPasswordTime") or 0) / AD_SECOND - AD_BEGAN
        return Lock(limit, window, _each(number(has, "badPwdCount", COUNT_MOST), limit, last), together=True,
                    # What it works out of the lock and its length itself.
                    locked=bool((number(has, "msDS-User-Account-Control-Computed") or 0) & 0x10))

    def _lock_policy(self, has, root):
        """A password policy's: the person's own, else the one the directory uses for everyone."""
        own = text_of((has.get("pwdpolicysubentry") or [b""])[0])
        if own:
            # (What it is, which every entry that is shown says: one that locks nobody may have nothing else.)
            found = [self._read(own, (*POLICY, "objectClass"))]
        else:
            # Which one OpenLDAP uses for everyone is in its configuration, which no service account sees: every one there is.
            found = [one["attributes"] for one in self._if_shown(lambda: self.search(root, "(objectClass=pwdPolicy)", list(POLICY))[0], [])]
            # 389 Directory Server has its own in the configuration too, and shows it to those it was told to.
            found = [one for one in found if any(one.values())] or [self._read("cn=config", POLICY)]
        # The strictest of them.
        policies = [_locks(one) for one in found if one.get("pwdlockout") or one.get("passwordlockout")]
        limit, window, lasts = min((one for one in policies if one[0]), default=(0 if policies else None, 0, 0))
        if own and not any(found[0].values()):
            limit, window = UNSEEN, 0
        now, locked_at, opens = time.time(), moment(has, "pwdAccountLockedTime"), moment(has, "accountUnlockTime")
        # (A time that is none, or one long past by its year: someone there has to open it.)
        locked = bool(has.get("pwdaccountlockedtime") and (not locked_at or not lasts or locked_at + lasts > now) or
                      has.get("accountunlocktime") and (not opens or opens > now))
        if has.get("passwordretrycount"):
            # 389 Directory Server's count, with the moment from which it begins anew.
            window, last = window or 1, moment(has, "retryCountResetTime") - (window or 1)
            return Lock(limit, window, _each(number(has, "passwordRetryCount", COUNT_MOST), limit, last), together=True, locked=locked)
        # One time for each, the last ones of them (they are written so that they sort). Without any it may be that none was wrong,
        # or that they are not shown.
        times = [moment({"at": [value]}, "at") for value in sorted(has.get("pwdfailuretime") or [])[-(limit or 1):]]
        return Lock(limit, window, times or None, locked=locked)

    def stopped(self, dn):
        """Why the person at dn may not sign in there whatever their password is, as far as the service account may see it:
        person_off, person_expired, person_locked; "" for none of them."""
        has = self._read(dn, STANDS)
        if (number(has, "userAccountControl") or 0) & 2 or text_of((has.get("nsaccountlock") or [b""])[0]).lower() == "true":
            return "person_off"
        # (Active Directory writes "never" as 0, or as the last moment it has a number for.)
        ends = moment(has, "krbPrincipalExpiration") or (number(has, "accountExpires") or 0) / AD_SECOND - AD_BEGAN
        if 0 < ends < time.time():
            return "person_expired"
        return "person_locked" if self.lock(dn).locked else ""

    def password_fits(self, entry, login, password):
        """Nothing when the password is the entry's own; raises why it is not, or why they may not sign in with it."""
        self._until(OPERATION_SECONDS)
        code = self._bind(entry["dn"], password, self._has_policy())
        if code == OK and self._policy() is None:
            return
        # Right, but to be changed first (2), comes with a bind that went well.
        why = self._refused_for() if code != OK else "password_expired"
        raise SignInError(why, login=login)


def _elements(data):
    """The elements of a BER value one after the other, (its tag, what it holds) each, up to the first that is not all there. A
    length is one byte, or one that says how many bytes of length follow: 389 Directory Server writes four of them for a 3."""
    at = 0
    while at + 2 <= len(data):
        size, begin = data[at + 1], at + 2
        if size & 0x80:
            begin += size & 0x7F
            size = int.from_bytes(data[at + 2:begin], "big")
        if begin + size > len(data):
            return
        yield data[at], data[begin:begin + size]
        at = begin + size


def _is_text(typed):
    """Whether a typed text can be sent at all: half of a letter (a lone surrogate, which a script can send) is none."""
    try:
        return bool(typed.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def number(has, name, most=None):
    """An attribute's first value as a whole number, None for none; with most, from 0 to that, and None for any other."""
    value = text_of((has.get(name.lower()) or [b""])[0])
    found = int(value) if re.fullmatch(r"-?[0-9]{1,20}", value) else None
    return found if found is None or most is None or 0 <= found <= most else None


def _forgets(seconds):
    """After how many seconds a directory forgets a wrong password, 0 for never."""
    return seconds if 0 < seconds < NEVER else 0


def _each(count, limit, last):
    """The moments of count wrong passwords of which the last one's alone is known, no more of them than lock; None for no count."""
    return None if count is None else [last] * min(count, limit or 0)


def _locks(policy):
    """What a password policy's attributes say: (the wrong password that locks, 0 for none; after how many seconds one is forgotten;
    how long a lock lasts, 0 for until somebody opens it)."""
    # (389 Directory Server knows each by two names, and answers by the one it was asked for.)
    by = lambda *names: next((name for name in names if policy.get(name.lower())), "")
    limit, window = by("pwdMaxFailure", "passwordMaxFailure"), by("pwdFailureCountInterval", "passwordResetFailureCount")
    on = text_of((policy.get("pwdlockout") or policy.get("passwordlockout") or [b""])[0]).lower()
    # "on" is its word, OpenLDAP's is TRUE; and in a policy of somebody's own it has only what was set there.
    usual = (DS_FAILURES, DS_FORGETS) if on == "on" else (0, 0)
    most = number(policy, limit, COUNT_MOST) if limit else usual[0]
    forgets = number(policy, window) if window else usual[1]
    return (most or 0) if on in ("true", "on") else 0, _forgets(forgets or 0), number(policy, "pwdLockoutDuration") or 0


def moment(has, name):
    """An attribute's first value, a time as LDAP writes it (20260102030405Z, with a part of a second or without), in seconds;
    0 for none, and for one before 1970, which no password was typed at."""
    found = re.match(r"([0-9]{14})(?:[.,][0-9]+)?Z\Z", text_of((has.get(name.lower()) or [b""])[0]))
    try:
        return max(0, calendar.timegm(time.strptime(found.group(1), "%Y%m%d%H%M%S"))) if found else 0
    except (ValueError, OverflowError):
        return 0


def text_of(value):
    """An attribute's value as text: what it is in UTF-8, else its bytes in hexadecimal."""
    try:
        return bytes(value).decode("utf-8")
    except UnicodeDecodeError:
        return bytes(value).hex()


def _look(db, provider, until, work):
    """work(directory) on a connection of the provider's, through its gate (reach.pass_through)."""
    until = until or reach.within(WHOLE_SECONDS)
    at = reach.at_of(*address_of(provider.settings["urls"][0])[:2]) if provider.settings["urls"] else ""

    def look():
        """The connection and the work on it."""
        with Directory(provider, db, until) as directory:
            return work(directory)

    return reach.pass_through(provider, at, until, look)


def ask(directory, login, password, limit=None):
    """check() on an open connection: the person's entry and groups as the service account sees them, then their own bind, the
    last on the connection. With no password, the person alone, unless the directory says that they may not sign in there."""
    of = directory.provider.id
    try:
        entry = directory.entry(login)
    except SignInError as e:
        if password and e.why in ("nobody", "several"):
            began = time.monotonic()
            if limit is not None:
                limit.nobody(directory.lock())
            time.sleep(max(0.0, min(_took.get(of, 0.05) - (time.monotonic() - began), directory.until - time.monotonic())))
        raise
    began = time.monotonic()
    person = directory.person(entry, login)
    if not password:
        why = directory.stopped(entry["dn"])
        if why:
            raise SignInError(why, login=login)
        return person
    # Counted here first, then the directory's own count is read: of two at one moment the second sees the first in one of them.
    counted = limit.before(person.subject) if limit is not None else None
    try:
        if counted is not None:
            directory.lock(entry["dn"]).spare(login, *counted)
        directory.password_fits(entry, person.login, password)
    except SignInError as e:
        if limit is not None and e.why == "password_expired":
            # Theirs, and to be changed: they come back with another one.
            limit.right()
        elif limit is not None and (e.outcome in ("down", "off") or e.why in ("person_tries", "person_stopped")):
            # Cut off before the directory said anything of it, or not sent; or theirs cannot sign in, whatever the password is.
            limit.unasked()
        elif limit is not None:
            limit.wrong()
        raise
    finally:
        _took[of] = min(1.0, time.monotonic() - began)
    if limit is not None:
        limit.right()
    return person


def check(db, provider, login, password, until=None, limit=None):
    """The Person (mapping.py) whose login and password these are. A person not found takes the time of one that is: the
    answer and its time tell no stranger which names there are. until: the moment it ends by (reach.within). Raises
    SignInError: the reaching ones, secret_*, bind_*, base_unknown, filter_bad, referred, no_subject, several, nobody,
    password_wrong, person_off, person_expired, person_locked, person_tries, person_stopped, password_expired, and what limit does
    (limits.Limit, the count of this person's wrong passwords). An empty password is password_wrong before anything is asked (a directory takes it for nobody at all, and
    says it signed in)."""
    if not password or not _is_text(password):
        raise SignInError("password_wrong", login=login)
    if limit is not None:
        # Told before anyone is asked: whoever had too many takes no connection of the directory's.
        limit.enter()
    return _look(db, provider, until, lambda directory: ask(directory, login, password, limit))


def find(db, provider, login, until=None):
    """The Person whose login this is, with no password (the Accounts page's Link, the rules' look at who gets what). Raises
    what check() raises but the password's."""
    return _look(db, provider, until, lambda directory: directory.person(directory.entry(login), login))


def people_in(directory, most=20):
    """The logins of the first people found where the settings look for them, whether there are more, and whether any of them
    shows the attribute that never changes (without it nobody signs in)."""
    s, base = directory.settings, directory.base()
    # Everyone the filter could find: a star where a typed login goes.
    found, more = directory.search(base, s["filter"].replace("{login}", "*"), [s["attr_login"], s["attr_id"]], most=most + 1)
    logins = sorted({text_of(one["attributes"][s["attr_login"].lower()][0]) if one["attributes"].get(s["attr_login"].lower())
                     else one["dn"] for one in found}, key=str.casefold)
    if not logins:
        raise SignInError("base_empty", base=base)
    return logins[:most], more or len(logins) > most, any(one["attributes"].get(s["attr_id"].lower()) for one in found)


def people(db, provider, most=20, until=None):
    """The logins of the first people found where the settings look for them, and whether there are more: ([...], bool), for
    the test's line. Raises the reaching ones, bind_*, base_unknown, base_empty, filter_bad, referred."""
    return _look(db, provider, until, lambda directory: people_in(directory, most)[:2])


def begins_encrypted(url):
    """Whether the port that is asked for StartTLS (ldap://) is one for LDAPS, which waits for a handshake and says nothing
    to a question before it. Nothing is sent there but the handshake."""
    host, port, ldaps = address_of(url)
    if ldaps:
        return False
    try:
        until = reach.within(CONNECT_SECONDS)
        reach.secure(lambda: reach.connect(host, port, until), ssl.create_default_context(), host, reach.at_of(host, port)).close()
    except SignInError as e:
        # A certificate that was looked at came out of one, whoever signed it.
        return e.why in ("tls_authority", "tls_name", "tls_expired")
    return True


def own_base(provider, db=None, until=None):
    """The place the directory itself says its people are in (its default naming context, with the preset's own part before
    it), for a base nobody typed; "" where it says none."""
    return _look(db, provider, until, lambda directory: directory.base())
