"""Wrong passwords at a directory, counted for the person they are typed for (SignInTry, the door "directory"), whatever address
they come from: a directory locks an account after a few of them, and whoever reaches a sign-in page could lock everyone out of
their work with it, or guess on from a thousand addresses. After MOST wrong ones in WITHIN seconds the directory is not asked for
that person, until the oldest of them is that old or they have signed in.

A person is who the directory says they are: EXAMPLE\\sena, sena@example.com, SENA and an e-mail address are one. So a try is
counted for the login that was typed, before anyone is asked (a login nobody has counts as well: whoever tries must not learn
from it which there are), and for the person it found, before their password is sent."""

import hashlib
import math
import secrets
import time

from .errors import SignInError

# One less than the fewest a directory is usually set to lock after.
MOST = 4
WITHIN = 1800
DOOR = "directory"


def plain(login):
    """A login without its domain, in either way of writing one, and without capitals."""
    return login.rsplit("\\", 1)[-1].split("@", 1)[0].casefold()


class Limit:
    """One person's password asked of one directory: enter() before it is asked anything, before() once it says who they are,
    then right(), unasked(), or nothing: a wrong one stays counted. nobody() where it knows no such person."""

    def __init__(self, db, provider_id, login):
        self.db, self.provider = db, provider_id
        self.typed = login
        self.login = self._key("login", plain(login))
        self.subject = ""
        # This try's own rows, to take them back by.
        self.mark = secrets.token_hex(8)

    def _key(self, what, value):
        """What a login or a person is counted under: no name of theirs is in the table."""
        return hashlib.sha256("\0".join((self.provider, what, value)).encode("utf-8", "replace")).hexdigest()

    def _refuse(self, db, key):
        """Raises person_tries while key has its wrong ones, with the minutes until the directory is asked again (two at least, as
        the words say "minutes")."""
        now = int(time.time())
        rows = db.rows("SELECT at FROM SignInTry WHERE door = ? AND address = ? AND at > ? ORDER BY at DESC LIMIT ?",
                       (DOOR, key, now - WITHIN, MOST))
        if len(rows) >= MOST:
            raise SignInError("person_tries", login=self.typed, minutes=max(2, math.ceil((rows[-1][0] + WITHIN - now) / 60)))

    def _count(self, *keys):
        """This try counted under keys: looked at and counted in one transaction, so that of many at one moment no more than
        MOST are asked."""
        def work(tx):
            """The old ones gone, each key not yet at its end, then this one."""
            now = int(time.time())
            tx.execute("DELETE FROM SignInTry WHERE door = ? AND at <= ?", (DOOR, now - WITHIN))
            for key in keys:
                self._refuse(tx, key)
            for key in keys:
                tx.execute("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES (?, ?, ?, 0, ?)", (DOOR, key, self.mark, now))

        self.db.write("sign-in-try:" + DOOR, work)

    def enter(self):
        """Raises person_tries for a login that had its wrong ones."""
        self._refuse(self.db, self.login)

    def before(self, subject):
        """The person's password is about to be sent: counted as a wrong one until it is known. Raises person_tries."""
        self.subject = self._key("person", subject)
        self._count(self.login, self.subject)

    def nobody(self):
        """The directory knows no such login."""
        self._count(self.login)

    def right(self):
        """Their own password: what was wrong before it is forgotten."""
        self.db.execute("DELETE FROM SignInTry WHERE door = ? AND address IN (?, ?)", (DOOR, self.login, self.subject))

    def unasked(self):
        """This try taken back: the password was not looked at, or another directory knows the login."""
        self.db.execute("DELETE FROM SignInTry WHERE door = ? AND attempt = ?", (DOOR, self.mark))
