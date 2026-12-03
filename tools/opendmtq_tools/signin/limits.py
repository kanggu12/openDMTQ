"""Wrong passwords at a directory, counted for the person they are typed for (SignInTry, the door "directory"), whatever address
they come from: a directory locks an account after a few of them, and whoever reaches a sign-in page could lock everyone out of
their work with it, or guess on from a thousand addresses. After the owner's number of wrong ones (the setting tries) in WITHIN
seconds the directory is not asked for that person, until the oldest of them is that old or they have signed in. Where the
directory shows how it locks people and how many wrong ones it has counted, at whatever door, none that could be the last one
before the lock is sent either (Lock).

A person is who the directory says they are: EXAMPLE\\sena, sena@example.com, SENA and an e-mail address are one. So a try is
counted for the login that was typed, before anyone is asked (a login nobody has counts as well: whoever tries must not learn
from it which there are), and for the person it found, before their password is sent. While the directory has not answered it is
there a second time (the door ASKED): the directory's own count does not have it yet."""

import hashlib
import math
import secrets
import time

from .errors import SignInError

WITHIN = 1800
# How far a directory's clock may be from this server's: what it forgets is waited for that much longer.
CLOCKS_APART = 90
DOOR, ASKED = "directory", "directory-asked"
# How long a directory may take for its answer before a try is taken for one that was never answered (a server that stopped).
ASKED_SECONDS = 15


def plain(login):
    """A login without its domain, in either way of writing one, and without capitals."""
    return login.rsplit("\\", 1)[-1].split("@", 1)[0].casefold()


def stopped(login, seconds):
    """person_tries for a person whose directory is not asked for that long: in minutes, two at least, as the words say
    "minutes"."""
    return SignInError("person_tries", login=login, minutes=max(2, math.ceil(seconds / 60)))


class Lock:
    """How a directory locks one person. limit: the wrong password that locks them (0: none does, None: it does not say); window:
    the seconds after which it forgets one (0: not before they sign in), or with together all of them, that long after the last;
    times: when the ones it has counted were (None: it does not say); locked: they are, now."""

    def __init__(self, limit, window, times, together=False, locked=False):
        self.limit, self.window, self.times, self.together, self.locked = limit, window, times, together, locked

    def spare(self, login, here=(), under_way=0):
        """Nothing where one more wrong password does not lock them; else raises person_tries with the minutes until the directory
        has forgotten enough, or person_stopped where it forgets none before they sign in. here: when their wrong ones at this
        server were, for a directory that does not show its own; under_way: how many more it is asked for at this moment, which
        are not in its count yet. Whoever is locked is asked for: it says so itself."""
        # (Where the first wrong one locks, nobody could ever sign in.)
        if self.locked or not self.limit or self.limit < 2:
            return
        now = time.time()
        times, lasts = sorted(here if self.times is None else self.times), self.window + CLOCKS_APART
        if self.window:
            times = [at for at in times if (times[-1] if self.together else at) + lasts > now]
        if len(times) + 1 < self.limit:
            if len(times) + under_way + 1 < self.limit:
                return
            # The others' answers are there in a moment.
            raise stopped(login, 0)
        if not self.window:
            raise SignInError("person_stopped", login=login)
        # The one that has to be forgotten before another may be wrong.
        raise stopped(login, times[-1 if self.together else len(times) + 1 - self.limit] + lasts - now)


class Limit:
    """One person's password asked of one directory: enter() before it is asked anything, before() once it says who they are,
    then right(), wrong() or unasked(). nobody() where it knows no such person."""

    def __init__(self, db, provider, login):
        self.db, self.provider = db, provider.id
        # The owner's number of wrong ones.
        self.most = provider.settings["tries"]
        self.typed = login
        self.login = self._key("login", plain(login))
        self.subject = ""
        # This try's own rows, to take them back by.
        self.mark = secrets.token_hex(8)

    def _key(self, what, value):
        """What a login or a person is counted under: no name of theirs is in the table."""
        return hashlib.sha256("\0".join((self.provider, what, value)).encode("utf-8", "replace")).hexdigest()

    def _refuse(self, db, key):
        """Raises person_tries while key has the owner's number of wrong ones, with the minutes until the directory is asked
        again."""
        now = int(time.time())
        rows = db.rows("SELECT at FROM SignInTry WHERE door = ? AND address = ? AND at > ? ORDER BY at DESC LIMIT ?",
                       (DOOR, key, now - WITHIN, self.most))
        if len(rows) >= self.most:
            raise stopped(self.typed, rows[-1][0] + WITHIN - now)

    def _wrong(self, db, key):
        """When the wrong ones under key were, {the try: when}, and the tries the directory has not answered yet."""
        asked = {row[0] for row in db.rows("SELECT attempt FROM SignInTry WHERE door = ? AND address = ?", (ASKED, key))}
        tries = {row[0]: row[1] for row in db.rows("SELECT attempt, at FROM SignInTry WHERE door = ? AND address = ?", (DOOR, key))}
        return {mark: at for mark, at in tries.items() if mark not in asked}, asked

    def _count(self, *keys, lock=None):
        """This try counted under keys, looked at and counted in one transaction, so that of many at one moment no more than the
        owner's number are asked. The last key is asked for now; with lock, how anyone is locked, it is nobody's. Gives when its
        wrong ones were, and how many more the directory is asked for at this moment."""
        def work(tx):
            """The old ones gone, each key not yet at its end, then this one."""
            now = int(time.time())
            tx.execute("DELETE FROM SignInTry WHERE door = ? AND at <= ?", (DOOR, now - WITHIN))
            tx.execute("DELETE FROM SignInTry WHERE door = ? AND at <= ?", (ASKED, now - ASKED_SECONDS))
            for key in keys:
                self._refuse(tx, key)
            had, asked = self._wrong(tx, keys[-1])
            if lock is not None:
                lock.spare(self.typed, had.values())
            for door, key in [(DOOR, key) for key in keys] + [(ASKED, keys[-1])] * (lock is None):
                tx.execute("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES (?, ?, ?, 0, ?)", (door, key, self.mark, now))
            return list(had.values()), len(asked)

        return self.db.write("sign-in-try:" + DOOR, work)

    def enter(self):
        """Raises person_tries for a login that had its wrong ones."""
        self._refuse(self.db, self.login)

    def before(self, subject):
        """The person's password is about to be sent: counted as a wrong one until it is known. Gives when their wrong ones here
        were in WITHIN seconds, and how many more of theirs are at the directory at this moment. Raises person_tries."""
        self.subject = self._key("person", subject)
        return self._count(self.login, self.subject)

    def nobody(self, lock):
        """The directory knows no such login. lock: how it locks anyone, for a login that nobody has to be answered as one that
        somebody has. Raises person_tries and person_stopped."""
        self._count(self.login, lock=lock)

    def right(self):
        """Their own password: what was wrong before it is forgotten, in whichever way their login was written. (A try that the
        directory has not answered yet may be a wrong one after this.)"""
        for mark in [*self._wrong(self.db, self.subject)[0], self.mark]:
            self.db.execute("DELETE FROM SignInTry WHERE door IN (?, ?) AND attempt = ?", (DOOR, ASKED, mark))
        # What was typed before the directory knew them by it; a wrong one of someone else's with this login stays theirs.
        for mark in self._wrong(self.db, self.login)[0]:
            self.db.execute("DELETE FROM SignInTry WHERE door = ? AND address = ? AND attempt = ?", (DOOR, self.login, mark))

    def wrong(self):
        """Not theirs: it stays counted, and from now on it is in the directory's own count."""
        self.db.execute("DELETE FROM SignInTry WHERE door = ? AND attempt = ?", (ASKED, self.mark))

    def unasked(self):
        """This try taken back: the password was not looked at, or another directory knows the login."""
        self.db.execute("DELETE FROM SignInTry WHERE door IN (?, ?) AND attempt = ?", (DOOR, ASKED, self.mark))
