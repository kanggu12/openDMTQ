"""Signing in with an ID and a password where the directory is one made here (made_directory.py), asked over LDAP as a real one is:
whose password it is shown and how often, which groups make an admin, and answers that no honest directory gives. The real ones
are in tests/signin/run.sh."""

import resource
import threading
import time
import tracemalloc
import unittest
from unittest import mock

from opendmtq_tools.signin import events, handoff, ldap, mapping, owner, providers, reach, trial
from opendmtq_tools.signin.errors import BadFields, LinksAsked, SignInError

from .made_directory import READER, Directory
from .test_signin_providers import HAVE, SignedIn

PLAYERS = {"rules": [], "default": "player"}


@unittest.skipUnless(HAVE and providers.library("ldap"), "needs ldap3 and cryptography (the tools image has them)")
class Directories(SignedIn):
    """Directories that are there, on each database of the run."""

    def made(self, **how):
        """A directory that runs until the test's end."""
        there = Directory()
        for name, value in how.items():
            setattr(there, name, value)
        there.__enter__()
        self.addCleanup(there.__exit__)
        return there

    def kept(self, db, there, name="Office", rules=PLAYERS, **more):
        """A provider that asks it, switched on."""
        return providers.add(db, {"kind": "ldap", "name": name, "on": True, "settings": there.settings(**more),
                                  "secrets": {"bind_password": "reader"}, "rules": rules})

    def sign_in(self, db, login, password="pw", address="192.0.2.7"):
        """What the site's question comes to."""
        return handoff.check_password(db, login, password, "site", "owner", address)

    def each(self):
        """Every database of the run, each in its own subtest."""
        for db in self.dbs:
            with self.subTest(dialect=db.dialect):
                yield db

    def test_two_that_know_one_login(self):
        # SSO-069: two directories with a person of the same login each: whoever signs in is asked of their own after the first
        # time, and the other one's person is not locked by it.
        for db in self.each():
            office, school = self.made(lock_after=3), self.made(lock_after=3)
            mine, theirs = office.person("juno", "office pw"), school.person("juno", "school pw")
            self.kept(db, office, "Office")
            self.kept(db, school, "School")
            self.assertEqual(self.sign_in(db, "juno", "office pw").account, "juno")
            # (Not in the same second.)
            db.execute("UPDATE IdentityLink SET last_at = last_at - 5")
            for _ in range(6):
                self.assertEqual(self.sign_in(db, "Juno", "school pw").account, "juno-2")
            self.assertEqual((office.wrong.get(mine, 0), school.wrong.get(theirs, 0)), (1, 0))
            self.assertEqual([pw for _, pw in office.shown], ["office pw", "school pw"])
            # And back: one of each at most, whoever comes when.
            db.execute("UPDATE IdentityLink SET last_at = last_at - 5")
            for _ in range(3):
                self.assertEqual(self.sign_in(db, "juno", "office pw").account, "juno")
            self.assertEqual((office.wrong.get(mine, 0), school.wrong.get(theirs, 0)), (0, 1))

    def test_a_persons_wrong_passwords(self):
        # SSO-069: somebody who guesses at one person's password, from another address each time and in every way the login can be
        # written: four are sent on and no more, for half an hour or until the person signs in; nobody is locked at the directory.
        for db in self.each():
            there = self.made(lock_after=5)
            sena, hara = there.person("sena", mail=["sena.kim@corp.example"]), there.person("hara")
            self.kept(db, there, filter="(|(uid={login})(mail={login}))")
            self.assertEqual(self.sign_in(db, "sena").account, "sena")
            there.shown.clear()
            spelled = ["sena", "SENA", "sena.kim@corp.example", "Sena.Kim@Corp.Example"] * 4 + ["sena@corp.example", "sena@elsewhere.example"] * 2
            came = [self.sign_in(db, login, f"guess {n}", f"198.51.100.{n}") for n, login in enumerate(spelled)]
            self.assertEqual([c.why for c in came[:5]], ["password_wrong"] * 4 + ["person_tries"])
            # (What is no login there says what it says of any: two more for the login it begins with.)
            self.assertEqual({c.why for c in came[4:16]}, {"person_tries"})
            self.assertEqual([c.why for c in came[16:]], ["nobody", "nobody", "person_tries", "person_tries"])
            self.assertEqual(({c.outcome for c in came}, {c.counts for c in came}), ({"wrong"}, {True}))
            self.assertTrue(28 <= came[-1].public()["minutes"] <= 30, came[-1].public())
            self.assertEqual((len(there.shown), there.wrong[sena]), (4, 4))
            # The person too, with the right one: told so; the others here are not.
            self.assertEqual((self.sign_in(db, "sena").why, self.sign_in(db, "hara").account), ("person_tries", "hara"))
            # In the record it is no wrong password: nobody looked at it, and the minutes are there.
            lines = [(e["outcome"], e["why"], e["who"], *sorted(e["values"])) for e in events.listed(db, providers.listed(db)[0].id, 30) if e["who"] == "sena"]
            self.assertEqual((lines[0], lines.count(("wrong", "password_wrong", "sena"))), (("refused", "person_tries", "sena", "minutes"), 4))
            # Nor does the test on the Sign-in page guess on.
            answer = trial.run(db, "ldap", {}, providers.listed(db)[0], login="sena", password="guess")
            self.assertEqual([s["why"] for s in answer["steps"] if s["state"] == "bad"], ["person_tries"])
            # Half an hour after the first of them.
            db.execute("UPDATE SignInTry SET at = at - 1801 WHERE door = 'directory'")
            self.assertEqual(self.sign_in(db, "sena").account, "sena")
            self.assertEqual(there.wrong.get(sena), None)
            # A person who forgot theirs and remembers: from the start each time.
            for _ in range(3):
                self.assertEqual([self.sign_in(db, "hara", pw).outcome for pw in ("a", "b", "c", "pw")], ["wrong"] * 3 + ["ok"])
            self.assertNotIn(hara, there.wrong)
            # A login that nobody has says no more of itself than one that somebody has.
            self.assertEqual([self.sign_in(db, "nobody-here", "x").outcome for _ in range(6)], ["wrong"] * 6)
            self.assertEqual(self.sign_in(db, "nobody-here", "x").why, "person_tries")
            self.assertEqual([tuple(r) for r in db.rows("SELECT address FROM SignInTry WHERE address LIKE '%sena%' OR address LIKE '%nobody%'")], [])

    def test_no_try_locks_anyone(self):
        # SSO-069: a directory that shows how it locks people and how many wrong ones it has counted, as Active Directory, OpenLDAP's
        # password policy and 389 Directory Server do: none is sent that could be the last one, whatever was typed wrong at other
        # doors, and however long somebody goes on.
        for db in self.each():
            for shows, forgets in (("ad", 1800), ("ad", 0), ("openldap", 0), ("openldap", 600), ("389", 600)):
                with self.subTest(shows=shows, forgets=forgets):
                    for old in providers.listed(db):
                        providers.remove(db, old.id)
                    there = self.made(lock_after=3, forgets=forgets, shows=shows)
                    sena, hara, _ = there.person("sena"), there.person("hara"), there.person("juno")
                    self.kept(db, there, preset="ad" if shows == "ad" else "openldap", attr_id="entryUUID", attr_login="uid", filter="(uid={login})",
                              groups="memberof")
                    self.assertTrue(self.sign_in(db, "sena").ok)
                    ends = "person_tries" if forgets else "person_stopped"
                    came = [self.sign_in(db, "sena", f"guess {n}", f"198.51.100.{n}") for n in range(6)]
                    self.assertEqual([c.why for c in came], ["password_wrong"] * 2 + [ends] * 4)
                    self.assertEqual({(c.outcome, c.counts) for c in came}, {("wrong", True)})
                    self.assertEqual(there.wrong[sena], 2)
                    # What the person reads: how long, where it is known. The directory's clock may be a minute and a half apart.
                    said = came[-1].public()
                    self.assertTrue((forgets + 60) / 60 <= said["minutes"] <= (forgets + 90) / 60 + 1 if forgets else "minutes" not in said, said)
                    # One wrong at work and one here; a login nobody has is answered as one that somebody has.
                    there.had(hara, time.time())
                    self.assertEqual([self.sign_in(db, "hara", "x").why for _ in range(3)], ["password_wrong"] + [ends] * 2)
                    self.assertEqual([self.sign_in(db, "nobody-here", "x").why for _ in range(3)], ["nobody"] * 2 + [ends])
                    # Half an hour later this server's own count is empty: the directory's says whether one more may be wrong.
                    there.later += 1900
                    db.execute("UPDATE SignInTry SET at = at - 1900")
                    came = [self.sign_in(db, "sena", f"guess {n}").why for n in range(4)]
                    self.assertEqual(came, ["password_wrong"] * 2 + [ends] * 2 if forgets else [ends] * 4)
                    self.assertEqual(there.wrong[sena], 2)
                    # A person who signs in, there or here, is asked for again; one who is locked is told so.
                    there.times.clear()
                    db.execute("DELETE FROM SignInTry")
                    self.assertTrue(self.sign_in(db, "sena").ok)
                    for _ in range(3):
                        there.had(sena, time.time() + there.later)
                    self.assertEqual(self.sign_in(db, "sena").why, "person_locked")

    def test_someone_who_is_off_there(self):
        # SSO-069: switched off or locked at the directory, whatever password they type: they are told so each time, and not that
        # they typed too many wrong ones; switched on again they sign in at once.
        for db in self.each():
            there = self.made()
            sena = there.person("sena")
            p = self.kept(db, there, tries=2)
            for answer, why in (((53, "Account inactivated. Contact system administrator.", None), "person_off"),
                                ((49, "80090308: LdapErr: DSID-0C090447, comment: AcceptSecurityContext error, data 775, v4563", None), "person_locked")):
                there.bound[sena] = answer
                self.assertEqual([self.sign_in(db, "sena").why for _ in range(4)], [why] * 4)
            there.bound.clear()
            self.assertEqual(self.sign_in(db, "sena").account, "sena")
            providers.remove(db, p.id)
            db.execute("DELETE FROM SiteUser")

    def test_a_lock_that_is_not_shown(self):
        # SSO-069: a directory that shows how it locks and not its counts, and one that shows neither, with the owner's own number of
        # wrong ones; where the first wrong one locks, people still sign in.
        for db in self.each():
            there = self.made(lock_after=3)
            there.entries["cn=staff,dc=example,dc=test"] = {"objectClass": ["pwdPolicy"], "pwdLockout": ["TRUE"], "pwdMaxFailure": [3]}
            sena = there.person("sena")
            p = self.kept(db, there)
            self.assertEqual([self.sign_in(db, "sena", "x").why for _ in range(3)], ["password_wrong"] * 2 + ["person_stopped"])
            self.assertEqual(there.wrong[sena], 2)
            del there.entries["cn=staff,dc=example,dc=test"]
            providers.change(db, p.id, {"settings": {"tries": 1}})
            there.person("hara")
            self.assertEqual([self.sign_in(db, "hara", "x").why for _ in range(2)], ["password_wrong", "person_tries"])
            there.entries["cn=staff,dc=example,dc=test"] = {"objectClass": ["pwdPolicy"], "pwdLockout": ["TRUE"], "pwdMaxFailure": [1]}
            there.person("juno")
            self.assertEqual(self.sign_in(db, "juno").account, "juno")
            for tries in (0, 21, True, "3", 2.5):
                with self.assertRaises(BadFields) as no:
                    providers.change(db, p.id, {"settings": {"tries": tries}})
                self.assertEqual(no.exception.fields, {"settings.tries": "not_tries"})

    def test_a_policy_of_ones_own(self):
        # SSO-069: somebody whose own policy locks them sooner than the directory locks the others. Where the service account may read
        # it, its numbers stand; where it may only see that there is one, one wrong password is sent on and no second before the
        # person signed in there. The others have the directory's number.
        for db in self.each():
            for shows, hides, locks in ((s, h, n) for s in ("ad", "openldap", "389") for h, n in ((True, 3), (True, 2), (False, 3))):
                with self.subTest(shows=shows, hides=hides, locks=locks):
                    for old in providers.listed(db):
                        providers.remove(db, old.id)
                    there = self.made(lock_after=10, forgets=600, shows=shows, hides=hides)
                    sena, hara = there.person("sena"), there.person("hara")
                    there.own[sena] = locks
                    self.kept(db, there, preset="ad" if shows == "ad" else "openldap", attr_id="entryUUID", attr_login="uid", filter="(uid={login})",
                              groups="memberof")
                    self.assertTrue(self.sign_in(db, "sena").ok)
                    most = 1 if hides else 2
                    came = [self.sign_in(db, "sena", f"guess {n}", f"198.51.100.{n}").why for n in range(6)]
                    # 389 Directory Server says when it begins anew, whoever may read its policies.
                    waits = "person_tries" if not hides or shows == "389" else "person_stopped"
                    self.assertEqual((came, there.wrong[sena]), (["password_wrong"] * most + [waits] * (6 - most), most))
                    # (OpenLDAP says nobody which of its policies is everyone's: the strictest that is shown.)
                    others = 2 if shows == "openldap" and not hides else 4
                    self.assertEqual([self.sign_in(db, "hara", "x").why for _ in range(5)], ["password_wrong"] * others + ["person_tries"] * (5 - others))
                    # An hour later: where nothing says that it was forgotten, the next one could lock them still.
                    there.later += 3600
                    db.execute("UPDATE SignInTry SET at = at - 3600")
                    came = [self.sign_in(db, "sena", f"guess {n}").why for n in range(3)]
                    self.assertEqual(came, ["person_stopped"] * 3 if waits == "person_stopped" else ["password_wrong"] * most + [waits] * (3 - most))
                    self.assertLess(there.wrong[sena], locks)
                    # They sign in at the directory, and here again.
                    there.times.pop(sena)
                    db.execute("DELETE FROM SignInTry")
                    self.assertTrue(self.sign_in(db, "sena").ok)

    def test_a_policy_of_ones_own_that_locks_nobody(self):
        # SSO-069: shown, with nothing of a lock in it: the owner's number of wrong ones, as for the others.
        there = self.made(shows="openldap")
        sena = there.person("sena", pwdPolicySubentry=["cn=open,ou=own,dc=example,dc=test"])
        there.entries["cn=open,ou=own,dc=example,dc=test"] = {"objectClass": ["pwdPolicy"], "pwdAttribute": ["userPassword"]}
        self.kept(self.lite, there)
        self.assertEqual([self.sign_in(self.lite, "sena", "x").why for _ in range(5)], ["password_wrong"] * 4 + ["person_tries"])
        self.assertEqual(there.wrong[sena], 4)

    def test_numbers_that_no_directory_has(self):
        # SSO-069: a directory's number is a number: nothing is made as long as it says, one that no directory has says nothing, and
        # the owner's number of wrong ones stands.
        ad = {"preset": "ad", "attr_id": "entryUUID", "attr_login": "uid", "filter": "(uid={login})", "groups": "memberof"}
        domain, config = "dc=example,dc=test", "cn=config"
        on = {"objectClass": ["nsslapdConfig"], "passwordLockout": ["on"], "passwordMaxFailure": [10], "passwordResetFailureCount": [600]}
        limit, again = {"lockoutThreshold": [10], "lockOutObservationWindow": [-600 * 10 ** 7]}, {"retryCountResetTime": ["20200102030405Z"]}
        for what, settings, place, says, has in (
                ("badPwdCount", ad, domain, limit, {"badPwdCount": [30_000_000]}), ("badPwdCount", ad, domain, limit, {"badPwdCount": [-3]}),
                ("badPwdCount", ad, domain, limit, {"badPwdCount": [10 ** 19]}), ("passwordRetryCount", {}, config, on, {"passwordRetryCount": [30_000_000], **again}),
                ("lockoutThreshold", ad, domain, {**limit, "lockoutThreshold": [3 * 10 ** 9]}, {"badPwdCount": [30_000_000]}),
                ("lockoutThreshold", ad, domain, {**limit, "lockoutThreshold": [-1]}, {"badPwdCount": [2]}),
                ("passwordMaxFailure", {}, config, {**on, "passwordMaxFailure": [3 * 10 ** 9]}, {"passwordRetryCount": [30_000_000], **again})):
            with self.subTest(what=what, has=has):
                there = self.made()
                there.entries[place] = {**there.entries.get(place, {}), **says}
                sena = there.person("sena", **has)
                p = self.kept(self.lite, there, f"{what} {has}"[:40], **settings)
                tracemalloc.start()
                try:
                    came = [self.sign_in(self.lite, "sena", "x").why for _ in range(5)]
                    most = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertEqual((came, there.wrong[sena]), (["password_wrong"] * 4 + ["person_tries"], 4))
                self.assertLess(most, 20_000_000)
                providers.remove(self.lite, p.id)
        # A window of a thousand years is one that never ends: no minutes of it in words.
        there = self.made(lock_after=3, shows="ad")
        there.person("sena")
        with mock.patch.object(there, "seen", lambda place, real=there.seen: {**real(place), **({"lockOutObservationWindow": [-10 ** 18]} if place == domain else {})}):
            self.kept(self.lite, there, **ad)
            self.assertEqual([self.sign_in(self.lite, "sena", "x").why for _ in range(3)], ["password_wrong"] * 2 + ["person_stopped"])

    def test_a_place_in_a_list_that_is_no_number(self):
        # SSO-041: a directory that gives a part of somebody's groups up to a number of thousands of digits: there may be more of them.
        there = self.made()
        banned = there.group("banned")
        sena = there.person("sena", groups=[there.group("staff")])
        there.entries[sena][f"memberOf;range=0-{'9' * 5000}"] = there.entries[sena].pop("memberOf")
        self.kept(self.lite, there, rules={"rules": [{"group": banned, "role": "refuse"}], "default": "player"}, groups="memberof")
        came = self.sign_in(self.lite, "sena")
        self.assertEqual((came.outcome, came.why), ("refused", "groups_cut"))

    def test_a_typo_in_another_spelling(self):
        # SSO-069: three typos by the e-mail address, then the right password by the ID: what was wrong before is forgotten in every
        # way the login is written. Someone else whose address begins as that ID keeps theirs.
        for db in self.each():
            there = self.made(lock_after=5)
            there.person("juno", mail=["j.park@corp.example"])
            other = there.person("juno.old", mail=["juno@elsewhere.example"])
            self.kept(db, there, filter="(|(uid={login})(mail={login}))")
            sign_in = lambda login, *pw: self.sign_in(db, login, *pw).why
            for _ in range(2):
                self.assertEqual([sign_in("j.park@corp.example", "typo") for _ in range(3)], ["password_wrong"] * 3)
                self.assertEqual(sign_in("juno"), "")
            self.assertEqual([sign_in("juno@elsewhere.example", "guess") for _ in range(2)], ["password_wrong"] * 2)
            self.assertEqual(sign_in("juno"), "")
            self.assertEqual([sign_in("juno@elsewhere.example", "guess") for _ in range(3)], ["password_wrong"] * 2 + ["person_tries"])
            self.assertEqual(there.wrong[other], 4)

    def test_guesses_at_one_moment(self):
        # SSO-069: sixteen at once are no more than one after another, also where the directory's own count stops them sooner, which
        # none of them is in yet when they are asked.
        for db, shows, locks in [(db, *how) for db in self.each() for how in (("", 5), ("openldap", 3))]:
            there = self.made(lock_after=locks, shows=shows)
            sena = there.person("sena")
            self.kept(db, there, f"Office {locks}")
            out, gate = [], threading.Barrier(16)

            def guess(con, n):
                """One of them."""
                gate.wait()
                out.append(self.sign_in(con, "sena", f"guess {n}").why)

            running = [threading.Thread(target=guess, args=(self.another(db), n)) for n in range(16)]
            for r in running:
                r.start()
            for r in running:
                r.join(60)
            self.assertTrue(set(out) <= {"password_wrong", "person_tries", "person_stopped", "timeout"} and len(out) == 16, out)
            self.assertIn("password_wrong", out)
            self.assertLess(there.wrong.get(sena, 0), locks)
            providers.remove(db, providers.listed(db)[0].id)

    def test_a_directory_that_is_cut_off_costs_nobody_a_try(self):
        # SSO-069: a password that was not looked at is no wrong one.
        there = self.made()
        there.person("sena")
        self.kept(self.lite, there)

        def gone(me, asked):
            """Gone before the person's own password is answered: the reader's is the only one it takes."""
            return me.end(0x61, 0) if asked[1][1].decode() == READER else me.con.shutdown(2)

        with mock.patch("tests.made_directory.Asked.bind", gone):
            self.assertEqual({self.sign_in(self.lite, "sena").outcome for _ in range(6)}, {"down"})
        self.assertEqual(self.sign_in(self.lite, "sena").account, "sena")

    def test_the_first_sign_in_of_a_start(self):
        # SSO-028: the library loads for longer than a directory may take, on a slow PC: the first person signs in all the same.
        there = self.made()
        there.person("sena")
        self.kept(self.lite, there)
        real, loads = ldap.library, iter([3.2])

        def slow():
            """Loaded once."""
            time.sleep(next(loads, 0))
            return real()

        with mock.patch.object(ldap, "library", slow):
            self.assertEqual(self.sign_in(self.lite, "sena").account, "sena")

    def test_the_group_a_rule_means(self):
        # SSO-040: an admins' group by its name alone, in a directory where the people of a club make groups of their own.
        rules = {"rules": [{"group": "Admins", "role": "admin"}], "default": "player"}
        for db in self.each():
            there = self.made()
            office = there.group("admins")
            there.person("sena", groups=[office])
            p = self.kept(db, there, rules=rules)
            self.assertEqual(p.rules["rules"], [{"group": office, "role": "admin"}], "kept by its place")
            club = there.group("admins", "ou=book-club,dc=example,dc=test")
            there.person("mallory", groups=[club])
            self.assertEqual((self.sign_in(db, "sena").admin, self.sign_in(db, "mallory").admin), (True, False))
            # Two of the name now: which of them, with the places to choose from.
            for work in (lambda: providers.change(db, p.id, {"rules": rules}), lambda: self.kept(db, there, "Second", rules)):
                with self.assertRaises(BadFields) as bad:
                    work()
                self.assertEqual(bad.exception.fields, {"rules.rules.0.group": "group_twice"})
                self.assertEqual({tuple(v) for v in bad.exception.choices.values()}, {(office, club)})
            with self.assertRaises(BadFields) as bad:
                providers.change(db, p.id, {"rules": {"rules": [{"group": "nowhere", "role": "admin"}]}})
            self.assertEqual((bad.exception.fields, bad.exception.choices), ({"rules.rules.0.group": "group_unknown"}, {}))
            # A change of something else asks nothing of it.
            asked = len(there.searched)
            providers.change(db, p.id, {"name": "Head office"})
            self.assertEqual(len(there.searched), asked)

    def test_freeipas_groups(self):
        # SSO-040: FreeIPA has every group a second time in a flat tree for old programs, and roles that may be called like one: the group
        # is meant; a person's entry names the rules about them beside their groups, which are none.
        for db in self.each():
            there = self.made()
            office = there.group("players", "cn=groups,cn=accounts,dc=example,dc=test")
            there.group("players", "cn=groups,cn=compat,dc=example,dc=test")
            role = there.group("players", "cn=roles,cn=accounts,dc=example,dc=test")
            rule = "ipaUniqueID=7a1c0000-0000-11ee-a000-000000000001,cn=hbac,dc=example,dc=test"
            for login, groups in (("juno", [office, rule]), ("mina", [role, rule])):
                there.person(login, groups=groups, under="cn=users,cn=accounts,dc=example,dc=test")
                there.person(login, groups=groups, under="cn=users,cn=compat,dc=example,dc=test")
            p = self.kept(db, there, preset="freeipa", base="", attr_id="entryUUID", rules={"rules": [{"group": "players", "role": "player"}], "default": "refuse"})
            self.assertEqual(p.rules["rules"], [{"group": office, "role": "player"}])
            self.assertEqual((self.sign_in(db, "juno").why, self.sign_in(db, "mina").why), ("", "rules_refuse"))
            with ldap.Directory(p, db) as directory:
                self.assertEqual(directory.person(directory.entry("juno"), "juno").groups, [office])

    def test_a_group_named_while_the_directory_was_away(self):
        # SSO-040: kept by its name, and looked at when someone of such a group signs in.
        rules = {"rules": [{"group": "banned", "role": "refuse"}, {"group": "admins", "role": "admin"}], "default": "player"}
        for db in self.each():
            there = self.made()
            office, club = there.group("admins"), "cn=admins,ou=book-club,dc=example,dc=test"
            there.person("sena", groups=[office])
            there.person("mallory", groups=[club])
            there.person("hara")
            with mock.patch.object(reach, "connect", side_effect=SignInError("no_answer", address="x")):
                p = self.kept(db, there, rules=rules)
            self.assertEqual(p.rules["rules"][1]["group"], "admins")
            self.assertEqual((self.sign_in(db, "sena").admin, self.sign_in(db, "mallory").admin), (True, False))
            # The club makes one: whose the rule's is cannot be told, and the owner's record says so.
            there.group("admins", "ou=book-club,dc=example,dc=test")
            for login in ("sena", "mallory"):
                came = self.sign_in(db, login)
                self.assertEqual((came.outcome, came.why, office in came.values["places"]), ("down", "group_twice", True))
            self.assertEqual(self.sign_in(db, "hara").account, "hara")

    def test_groups_that_are_not_all_there(self):
        # SSO-041: someone in more groups than the directory gives, or this server follows, and a rule that keeps one group out:
        # not let in by what was left out. Where no rule looks at a group, or an earlier one fits, nothing is missing.
        for db in self.each():
            for how, many, groups in (("memberof", 600, {}), ("memberof", 60, {"ranges": 50, "answers": "half"}), ("search", 60, {"size": 50}), ("search", 600, {})):
                with self.subTest(how=how, many=many, **groups):
                    there = self.made(**groups)
                    banned, staff = there.group("banned"), there.group("staff")
                    sena = there.person("sena", groups=[staff])
                    named = [there.group(f"g{n}") for n in range(many)]
                    # The last of them is inside the one that is kept out.
                    there.entries[named[-1]]["memberOf"] = [banned]
                    there.entries[banned]["member"] = [named[-1]]
                    there.entries[sena]["memberOf"] = named + [staff]
                    for place in (*named, staff):
                        there.entries[place]["member"] = [sena]
                    rule = lambda group, role: {"group": group, "role": role}
                    settings = {"groups": how, "groups_filter": "(member={dn})"}
                    p = self.kept(db, there, rules={"rules": [rule(banned, "refuse")], "default": "player"}, **settings)
                    came = self.sign_in(db, "sena")
                    self.assertEqual((came.outcome, came.why), ("refused", "groups_cut"))
                    self.assertEqual(db.value("SELECT COUNT(*) FROM SiteUser"), 0)
                    providers.change(db, p.id, {"rules": PLAYERS})
                    self.assertEqual(self.sign_in(db, "sena").account, "sena")
                    if how == "memberof" and not groups:
                        providers.change(db, p.id, {"rules": {"rules": [rule(named[0], "player"), rule(banned, "refuse")], "default": "refuse"}})
                        self.assertEqual(self.sign_in(db, "sena").account, "sena")
                    providers.remove(db, p.id)
                    db.execute("DELETE FROM SiteUser")

    def test_more_groups_than_one_answer_has(self):
        # SSO-041: Active Directory gives a person's groups in parts: all of them are read.
        there = self.made(ranges=20)
        banned = there.group("banned")
        there.person("sena", groups=[there.group(f"g{n}") for n in range(50)] + [banned])
        self.kept(self.lite, there, rules={"rules": [{"group": banned, "role": "refuse"}], "default": "player"}, groups="memberof")
        self.assertEqual(self.sign_in(self.lite, "sena").why, "rules_refuse")

    def test_an_answer_without_end(self):
        # SSO-015: a directory that answers without end, or with something no answer is: given up, with the memory of a sign-in.
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        for answers in ("endless", "deep"):
            there = self.made(answers=answers)
            p = self.kept(self.lite, there, answers)
            began = time.monotonic()
            came = self.sign_in(self.lite, "sena")
            self.assertEqual((came.outcome, came.why), ("down", "not_ldap"), answers)
            self.assertLess(time.monotonic() - began, 4)
            providers.turn(self.lite, p.id, False)
        # In kilobytes: what Linux counts in.
        self.assertLess(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before, 120_000)

    def test_an_id_that_is_none(self):
        # SSO-015: what a directory gives for a person's lasting id, where no database could keep it or two would be one.
        for db in self.each():
            there = self.made()
            for login, subject in (("long", "x" * 256), ("zero", "a\0b"), ("line", "a\nb"), ("none", "")):
                there.person(login, subject=subject)
            there.person("sena", cn=["Se\0na"], displayName=["S" * 5000])
            self.kept(db, there)
            for login in ("long", "zero", "line", "none"):
                self.assertEqual(self.sign_in(db, login).why, "no_subject", login)
            self.assertEqual(self.sign_in(db, "sena").account, "sena")
            # A password as a form can send one, and no text can be written: a wrong one.
            self.assertEqual(self.sign_in(db, "sena", "\ud800").outcome, "wrong")
            self.assertEqual(self.sign_in(db, "\ud800sena").outcome, "wrong")

    def test_how_a_password_stands(self):
        # SSO-059: what 389 Directory Server answers a right password with, to the byte: its lengths are four bytes long, it calls
        # an account that was switched off locked, and a password to be changed first comes with a bind that went well.
        for code, words, policy, why in (
                (53, "Account inactivated. Contact system administrator.", b"0\x84\0\0\0\x03\x81\x01\x01", "person_off"),
                (19, "Exceed password retry limit. Please try later.", b"0\x84\0\0\0\x03\x81\x01\x01", "person_locked"),
                (53, "Too many failed logins.\n", None, "person_locked"), (53, "Entry permanently locked.\n", None, "person_locked"),
                (53, "Account (Kerberos principal) is expired", None, "person_expired"),
                (49, "password expired!", b"0\x84\0\0\0\x03\x81\x01\0", "password_expired"),
                (0, "", b"0\x84\0\0\0\x0e\xa0\x84\0\0\0\x05\x80\x03\x01Q\x80\x81\x01\x02", "password_expired"),
                # One of the sign-ins it gives after the end, and one whose password ends soon: they are in.
                (0, "", b"0\x84\0\0\0\t\xa0\x84\0\0\0\x03\x81\x01\x01", ""),
                (0, "", b"0\x84\0\0\0\x0b\xa0\x84\0\0\0\x05\x80\x03\x01Q\x80", "")):
            there = self.made()
            there.bound[there.person("sena")] = (code, words, policy)
            p = self.kept(self.lite, there, f"Answered {code}, {words[:20].strip()} {(policy or b'')[-2:].hex()}")
            self.assertEqual(self.sign_in(self.lite, "sena").why, why, policy)
            providers.turn(self.lite, p.id, False)

    def test_a_person_looked_up_who_may_not_sign_in_there(self):
        # SSO-062: found by the service account, with no password of theirs: switched off there, ended or locked is said in the words
        # their own sign-in has, as each directory writes it; one it says nothing of is found.
        there = self.made()
        p = self.kept(self.lite, there, attr_id="entryUUID")
        ended, later = (int((time.time() + away + ldap.AD_BEGAN) * ldap.AD_SECOND) for away in (-86400, 86400))
        for login, why, more in (
                ("on.ad", "", {"userAccountControl": ["512"], "accountExpires": [str(later)]}),
                ("off.ad", "person_off", {"userAccountControl": ["514"]}),
                ("ended.ad", "person_expired", {"userAccountControl": ["512"], "accountExpires": [str(ended)]}),
                # Never, in both ways it is written.
                ("ever.ad", "", {"accountExpires": ["0"]}), ("always.ad", "", {"accountExpires": [str(2 ** 63 - 1)]}),
                ("off.389", "person_off", {"nsAccountLock": ["TRUE"]}), ("on.389", "", {"nsAccountLock": ["false"]}),
                ("ended.ipa", "person_expired", {"krbPrincipalExpiration": ["20200102030405Z"]}),
                ("locked", "person_locked", {"pwdAccountLockedTime": ["000001010000Z"]})):
            there.person(login, **more)
            answer = trial.run(self.lite, "ldap", {}, p, login=login)
            self.assertEqual([s["why"] for s in answer["steps"] if s["state"] == "bad"], [why] if why else [], login)
            self.assertEqual((answer["found"]["person"] or {}).get("login"), None if why else login)
        # Nothing was shown to it as a password.
        self.assertEqual(there.shown, [])

    def test_a_reader_whose_password_is_to_be_changed(self):
        # SSO-063: taken by the directory, and told nothing until it has another one: said of the account, not of its questions.
        there = self.made()
        there.person("sena")
        there.bound[READER] = (0, "", b"0\x84\0\0\0\x0c\xa0\x84\0\0\0\x03\x80\x01\0\x81\x01\x02")
        p = self.kept(self.lite, there)
        answer = trial.run(self.lite, "ldap", {}, p)
        self.assertEqual([(s["key"], s["why"]) for s in answer["steps"] if s["state"] == "bad"], [("bind", "bind_off")])
        came = self.sign_in(self.lite, "sena")
        self.assertEqual((came.outcome, came.why), ("down", "bind_off"))

    def test_people_whose_lasting_id_is_not_shown(self):
        # SSO-063: a reader that may not see the attribute, or one nobody has: nobody could sign in, and the test says it
        # before the first one tries.
        there = self.made()
        there.person("sena")
        p = self.kept(self.lite, there)
        for attribute, stopped in (("entryUUID", []), ("nsUniqueId", [("person", "no_subject")])):
            answer = trial.run(self.lite, "ldap", {"settings": {"attr_id": attribute}}, p)
            self.assertEqual([(s["key"], s["why"]) for s in answer["steps"] if s["state"] == "bad"], stopped)
            # The people are found all the same, which the test says.
            self.assertEqual([s["values"]["people"] for s in answer["steps"] if s["key"] == "base"], ["sena"])

    def test_starttls_at_the_port_for_ldaps(self):
        # SSO-063: it waits for a handshake and says nothing to a question: no directory that is away, the other port.
        there = self.made()
        p = self.kept(self.lite, there)
        with mock.patch.object(ldap, "CONNECT_SECONDS", 0.5):
            answer = trial.run(self.lite, "ldap", {"settings": {"urls": [there.url.replace("ldaps:", "ldap:")]}}, p)
        self.assertEqual([(s["key"], s["why"]) for s in answer["steps"] if s["state"] == "bad"], [("reach", "not_ldap")])

    def test_the_same_people_by_another_attribute(self):
        # SSO-068: the owner says that the people are the same: their links go by the new attribute from then on, so that they sign in
        # to their accounts as before; who is gone there is linked no more. Where nobody shows the new one nothing is changed.
        for db in self.each():
            there = self.made()
            there.person("sena", subject="6c8a3f2e-0000-4000-8000-000000000001", employeeNumber=["1001"])
            there.person("juno", subject="6c8a3f2e-0000-4000-8000-000000000002", employeeNumber=["1002"])
            p = self.kept(db, there)
            for who in ("sena", "juno"):
                self.assertEqual(self.sign_in(db, who).account, who)
            del there.entries["uid=juno,ou=people,dc=example,dc=test"]
            with self.assertRaises(SignInError) as no:
                providers.change(db, p.id, {"settings": {"attr_id": "carLicense"}, "links": "keep"})
            self.assertEqual((no.exception.why, providers.one(db, p.id).settings["attr_id"]), ("no_subject", "entryUUID"))
            self.assertEqual(providers.change(db, p.id, {"settings": {"attr_id": "employeeNumber"}, "links": "keep"}).unlinked, 1)
            self.assertEqual({r[0]: r[1] for r in db.rows("SELECT account, subject FROM IdentityLink")}, {"sena": "1001"})
            self.assertEqual((self.sign_in(db, "sena").account, db.value("SELECT COUNT(*) FROM SiteUser")), ("sena", 2))

    def test_numbers_that_were_somebody_elses(self):
        # SSO-068: the new attribute has numbers that the old one had too, for others. Everybody keeps their own account: in a row, in a
        # ring, and where the one whose number it was is gone; whom two of them have is nobody's.
        for db in self.each():
            there = self.made()
            was = {"gone": 300, "juno": 100, "sena": 200, "hara": 400, "bora": 500, "mina": 600, "yuri": 700}
            now = {"juno": 200, "sena": 300, "hara": 500, "bora": 400, "mina": 900, "yuri": 900}
            for who, number in was.items():
                there.person(who, employeeNumber=[number], **({"roomNumber": [now[who]]} if who in now else {}))
            p = self.kept(db, there, attr_id="employeeNumber")
            for who in was:
                self.assertEqual(self.sign_in(db, who).account, who)
            del there.entries["uid=gone,ou=people,dc=example,dc=test"]
            mine = lambda: {r[0]: r[1] for r in db.rows("SELECT account, subject FROM IdentityLink")}
            new = owner.change(db, p.id, {"attr_id": "roomNumber", "links": "keep"})
            self.assertEqual((new.settings["attr_id"], new.unlinked), ("roomNumber", 3))
            self.assertEqual(mine(), {who: str(now[who]) for who in ("juno", "sena", "hara", "bora")})
            for who in mine():
                self.assertEqual(self.sign_in(db, who).account, who)
            # Who is changed back, and what another page changed meanwhile: they were looked up by what is not there any more.
            real = providers._by_another_id

            def meanwhile(con, old, fields):
                """The attribute changed on another page while this one looks."""
                found = real(con, old, fields)
                con.execute("UPDATE IdentityProvider SET settings = REPLACE(settings, 'roomNumber', 'uid') WHERE id = ?", (old.id,))
                return found

            before = mine()
            with mock.patch.object(providers, "_by_another_id", meanwhile), self.assertRaises(LinksAsked) as asked:
                providers.change(db, p.id, {"settings": {"attr_id": "employeeNumber"}, "links": "keep"})
            self.assertEqual((asked.exception.linked, mine()), (4, before))

    def test_an_id_that_somebody_there_has(self):
        # SSO-043: a new ID that a directory knows as someone's is theirs: with an account of that name their right password would be a
        # wrong one here. Their own account may have it; what is no login, nobody's, the owner's, or asked while the directory is away
        # or makes no accounts, is nobody's.
        for db in self.each():
            there = self.made()
            mina, _ = there.person("mina", mail=["mina@corp.example"]), there.person("sena", mail=["sena@corp.example"])
            p = self.kept(db, there, filter="(|(uid={login})(mail={login}))")
            known = lambda login, account="": handoff.known_elsewhere(db, login, account, "owner")
            self.assertEqual([known(x) for x in ("mina", "MINA", "sol", "owner", "", "x" * 192, "a b", "*")], [True, True] + [False] * 6)
            self.assertEqual(self.sign_in(db, "mina").account, "mina")
            db.execute("UPDATE SiteUser SET name = 'sol' WHERE name = 'mina'")
            db.execute("UPDATE IdentityLink SET account = 'sol'")
            self.assertEqual([known("mina", "SOL"), known("mina", "someone"), known("mina"), known("sena", "sol")], [False, True, True, True])
            self.assertEqual({who for who, _ in there.shown}, {mina}, "somebody's password was sent")
            # Two by one login: neither can sign in by it, and no third one takes it.
            there.entries["uid=sena,ou=people,dc=example,dc=test"]["mail"] = ["mina"]
            self.assertTrue(known("mina", "sol"))
            providers.change(db, p.id, {"make_accounts": False})
            self.assertFalse(known("sena"))
            providers.change(db, p.id, {"make_accounts": True})
            providers.turn(db, p.id, False)
            self.assertFalse(known("sena"))
            providers.turn(db, p.id, True)
            self.assertTrue(known("sena"))
            # Away: the ID is nobody's, within the time of a sign-in.
            there.answers = "endless"
            began = time.monotonic()
            self.assertFalse(known("sena"))
            self.assertLess(time.monotonic() - began, handoff.CHECK_SECONDS + 1)

    def test_a_persons_place(self):
        # SSO-040: the same group in another spelling of its place; a path at the top with its slash or without.
        person = mapping.Person("s", "sena", groups=["cn=Admins, all,ou=x", "CN=Staff, OU=Groups,DC=example", "/admins", "/club/admins"])
        role = lambda group: mapping.role_of({"rules": [{"group": group, "role": "admin"}], "default": "player"}, person)
        self.assertEqual([role(g) for g in ("cn=staff,ou=groups,dc=example", "staff", "admins", "/admins", "/club/admins", "club/admins", "Admins")],
                         ["admin", "player", "admin", "admin", "admin", "admin", "player"])


if __name__ == "__main__":
    unittest.main()
